"""Making events and changing them. Little else writes to the tables of this module: sign-ups count the seats that are taken,
and the hackathon's pages have two switches of their own.

A change that can't be made raises NotAllowed, with a message for the page. Who may ask for a change at all is up to the
page (access/rules.py), except for one rule that is kept here: where an event has the block "yes", only an admin puts it
on the website.
"""

from django.apps import apps as global_apps
from django.db import transaction
from django.db.models import Max, ProtectedError
from django.utils import timezone
from django.utils.text import slugify

from access.models import EventJob
from access.rules import is_admin
from access.services import give_job

from . import notify
from .blocks import FIRST_KINDS, in_order, missing_from
from .models import Event, EventKind, Question

Status = Event.Status
NOT_AN_EVENT = {"faculty-requests"}  # the other pages under /manage/


class NotAllowed(Exception):
    """This can't be done with the event as it is now. The message says why."""


def _fresh(event) -> Event:
    """The event as it is right now, and nobody else changes it until this change is saved."""
    return Event.objects.select_for_update().get(pk=event.pk)


# --- Making an event, and changing it ----------------------------------------------------------------


def new_slug(title: str) -> str:
    """A short link made from the title, that no other event has."""
    base = slugify(title)[:40].strip("-") or "event"
    taken = NOT_AN_EVENT | set(Event.objects.filter(slug__startswith=base).values_list("slug", flat=True))
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


def _put_blocks(event, names) -> None:
    """Without the block for it, nobody signs up. Where the block is new, sign-up starts switched on."""
    was_there = "signup" in event.blocks
    event.blocks = in_order(names)
    event.registration_enabled = event.has("signup") and (event.registration_enabled or not was_there)


def _become(event, kind) -> None:
    event.kind, event.kl_only = kind, kind.kl_only
    _put_blocks(event, kind.blocks)


@transaction.atomic
def make_event(by, *, title, kind, starts_at, ends_at, **details) -> Event:
    """A new draft, with the blocks of its kind. Whoever makes it is its organiser, and may upload its lists. An admin
    needs no job for that."""
    event = Event(title=title, slug=new_slug(title), starts_at=starts_at, ends_at=ends_at, status=Status.DRAFT, **details)
    _become(event, kind)
    event.save()
    if not is_admin(by):
        give_job(event, by, EventJob.Job.ORGANISER, switches={"import": True}, by=by)
    return event


@transaction.atomic
def change(event, *, kind=None, **values) -> Event:
    """Save new values. Another kind brings its own blocks."""
    event = _fresh(event)
    if kind and kind != event.kind:
        _become(event, kind)
    for name, value in values.items():
        setattr(event, name, value)
    event.save()
    return event


@transaction.atomic
def set_blocks(event, names, *, kind, kl_only) -> Event:
    """Switch single blocks on or off. What is there already, such as the teams, stays when its block goes, and shows
    again when the block comes back."""
    _check_blocks(names)
    event = _fresh(event)
    event.kind, event.kl_only = kind, kl_only
    _put_blocks(event, names)
    event.save()
    return event


def _check_blocks(names) -> None:
    if not names:
        raise NotAllowed("Switch on at least one thing.")
    if missing := missing_from(names):
        raise NotAllowed(" ".join(f"“{block.label}” needs “{needed.label}”." for block, needed in missing))


@transaction.atomic
def set_signup(event, is_open: bool) -> Event:
    """Whether people can sign up on the website. The organisers can always add someone themselves."""
    event = _fresh(event)
    if not event.has("signup"):
        raise NotAllowed("Nobody signs up for this event on the website: the organisers add everyone.")
    event.registration_enabled = is_open
    event.save()
    return event


# --- From a draft to the website, and back -----------------------------------------------------------


def needs_a_yes(event, person) -> bool:
    """Whether an admin has to look at the event before this person can put it on the website."""
    return event.has("yes") and not is_admin(person)


def _move(event, status) -> None:
    """To another status. Asking for a yes, and what came of it, is over then."""
    event.status, event.asked_at, event.asked_by, event.sent_back_note = status, None, None, ""
    event.save()


@transaction.atomic
def publish(event, by) -> Event:
    """Put a draft, or a cancelled event, on the website. When an organiser had asked for it, this is the yes, and they
    hear about it."""
    event = _fresh(event)
    if needs_a_yes(event, by):
        raise NotAllowed("An admin has to say yes first.")
    asked_by = event.asked_by if event.asked_at else None
    _move(event, Status.PUBLISHED)
    if asked_by and asked_by != by:
        notify.said_yes(event, asked_by)
    return event


@transaction.atomic
def ask(event, by) -> Event:
    """Ask the admins to put a draft on the website."""
    event = _fresh(event)
    if not event.is_draft:
        raise NotAllowed("Only a draft can wait for a yes.")
    if not event.asked_at:
        event.asked_at, event.asked_by, event.sent_back_note = timezone.now(), by, ""
        event.save()
        notify.asked(event)
    return event


@transaction.atomic
def send_back(event, by, note: str) -> Event:
    """An admin doesn't say yes yet. The note says what has to change, and the organiser can ask again after that."""
    event = _fresh(event)
    if event.stage != Event.Stage.WAITING:
        raise NotAllowed("This event isn't waiting for a yes any more.")
    if not note:
        raise NotAllowed("Write what has to change first.")
    asked_by = event.asked_by
    _move(event, Status.DRAFT)
    event.sent_back_note = note
    event.save()
    if asked_by and asked_by != by:
        notify.sent_back(event, asked_by)
    return event


@transaction.atomic
def hide(event) -> Event:
    """Take the event off the website: it is a draft again. Only while nobody has a place, because the event would
    disappear for them without a word."""
    event = _fresh(event)
    if event.status != Status.PUBLISHED:
        raise NotAllowed("This event isn't on the website.")
    if event.registrations.exists():
        raise NotAllowed("People have signed up already. Cancel the event instead: they still see its page then, and that it was cancelled.")
    _move(event, Status.DRAFT)
    return event


@transaction.atomic
def cancel(event, *, note="", email=False) -> Event:
    """The event doesn't happen. Its page stays and says so, and an email can tell everyone who has a place."""
    event = _fresh(event)
    if event.status != Status.PUBLISHED:
        raise NotAllowed("Only an event that is on the website can be cancelled.")
    _move(event, Status.CANCELLED)
    if email:
        notify.cancelled(event, note)
    return event


@transaction.atomic
def delete_draft(event) -> None:
    """Only a draft with nobody in it. Everything else stays, for the reports and for whoever took part."""
    event = _fresh(event)
    if not event.is_draft:
        raise NotAllowed("Only a draft can be deleted.")
    try:
        with transaction.atomic():
            event.delete()
    except ProtectedError:
        raise NotAllowed("There are people, teams or rooms in this event already, so it can't be deleted.") from None


# --- Questions at sign-up ----------------------------------------------------------------------------


def _new_key(event, label) -> str:
    """The question's permanent ID: its column in the Excel files."""
    base = slugify(label)[:40].strip("-") or "question"
    taken = set(event.questions.values_list("key", flat=True))
    key, n = base, 2
    while key in taken:
        key, n = f"{base}-{n}", n + 1
    return key


@transaction.atomic
def save_question(question) -> Question:
    """A new question goes to the end of the list. What may still change once people have answered is in Question.clean()."""
    if not question.pk:
        question.key = _new_key(question.event, question.label)
        question.position = (question.event.questions.aggregate(last=Max("position"))["last"] or 0) + 1
    question.save()
    return question


@transaction.atomic
def move_question(question, *, up: bool) -> None:
    """Swap it with the one before or after it."""
    order = list(question.event.questions.all())
    here = order.index(question)
    there = here - 1 if up else here + 1
    if 0 <= there < len(order):
        order[here], order[there] = order[there], order[here]
    for position, other in enumerate(order, start=1):
        if other.position != position:
            Question.objects.filter(pk=other.pk).update(position=position)


@transaction.atomic
def delete_question(question) -> None:
    if question.event.has_answers():
        raise NotAllowed("People have signed up already. Hide the question instead: their answers stay in the Excel files.")
    question.delete()


# --- Kinds of event ----------------------------------------------------------------------------------


@transaction.atomic
def save_kind(kind) -> EventKind:
    """A new kind goes to the end of the list. The events that are there already keep the blocks they have."""
    _check_blocks(kind.blocks)
    kind.blocks = in_order(kind.blocks)
    if not kind.pk:
        base = slugify(kind.name)[:16].strip("-") or "kind"
        slug, n = base, 2
        while EventKind.objects.filter(slug=slug).exists():
            slug, n = f"{base}-{n}", n + 1
        kind.slug = slug
        kind.position = (EventKind.objects.aggregate(last=Max("position"))["last"] or 0) + 1
    kind.save()
    return kind


def ensure_kinds(apps=global_apps, **kwargs) -> None:
    """Runs after every migrate: a database without kinds of event gets the first ones, and an event without blocks (made by
    an older version of the website) gets those of its kind."""
    EventKind, Event = apps.get_model("events", "EventKind"), apps.get_model("events", "Event")
    if not EventKind.objects.exists():
        EventKind.objects.bulk_create(EventKind(position=position, **kind) for position, kind in enumerate(FIRST_KINDS))
    for kind in EventKind.objects.all():
        Event.objects.filter(kind=kind.slug, blocks=[]).update(blocks=kind.blocks)
