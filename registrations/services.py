"""Getting a place at an event and giving it back. Someone who signs up goes through register(), everybody who is added by
someone else through add_person(), and everybody who leaves through cancel(). The database guards seats and duplicates.
"""

from dataclasses import dataclass

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.template.loader import render_to_string
from django.utils import timezone

from events.models import CLOSED_TO_REGISTRATION, Event
from mailer.models import OutboxEmail
from mailer.services import enqueue_email
from people.finder import find_or_create
from people.models import Person
from teams.services import leave as leave_team

from .models import Registration
from .notify import notify_added

Source = Registration.Source
KL_ONLY = "This event is for people from KL University only, so give their KL ID or their KL email."


class RegistrationError(Exception):
    """A registration that cannot happen, with a message fit for the person."""


class EventFull(RegistrationError):
    pass


def _take_seat(event: Event) -> None:
    if event.seats is None:
        Event.objects.filter(pk=event.pk).update(seats_taken=F("seats_taken") + 1)
        return
    # The conditional update is the seat lock: only one of two people
    # racing for the last seat gets a row back.
    taken = Event.objects.filter(pk=event.pk, seats_taken__lt=F("seats")).update(
        seats_taken=F("seats_taken") + 1
    )
    if not taken:
        raise EventFull("All seats are taken.")


def _release_seat(event: Event) -> None:
    Event.objects.filter(pk=event.pk, seats_taken__gt=0).update(seats_taken=F("seats_taken") - 1)


def register(
    *,
    event: Event,
    person,
    answers: dict | None = None,
    source: str = Source.ONLINE,
    created_by=None,
) -> tuple[Registration, bool]:
    """Give a person a place. Returns (registration, created). Safe to call twice."""
    if source == Source.ONLINE and not event.registration_enabled:
        raise RegistrationError(CLOSED_TO_REGISTRATION)
    if source == Source.ONLINE and event.kl_only and not person.is_from_kl:
        raise RegistrationError(KL_ONLY)  # an organiser may still add someone from elsewhere
    answers = answers or {}
    takes_seat = source in Registration.SEAT_SOURCES
    for _attempt in range(3):
        try:
            with transaction.atomic():
                existing = (
                    Registration.objects.select_for_update().filter(event=event, person=person).first()
                )
                if existing and existing.is_confirmed:
                    return existing, False
                if takes_seat:
                    _take_seat(event)
                if existing:
                    existing.status = Registration.Status.CONFIRMED
                    existing.cancelled_at = None
                    existing.cancelled_by = None
                    existing.answers = answers
                    existing.form_version = event.form_version
                    existing.source, existing.created_by = source, created_by or person
                    existing.save()
                    return existing, True
                registration = Registration.objects.create(
                    event=event,
                    person=person,
                    answers=answers,
                    form_version=event.form_version,
                    source=source,
                    created_by=created_by or person,
                )
                return registration, True
        except IntegrityError:
            # Either the same person registered twice at the same moment, or
            # (very rarely) two pass codes collided. Both roll back the seat.
            existing = Registration.objects.filter(
                event=event, person=person, status=Registration.Status.CONFIRMED
            ).first()
            if existing:
                return existing, False
    raise RegistrationError("Your registration could not be saved. Please try again.")


@dataclass(frozen=True)
class Added:
    """What add_person() did."""

    registration: Registration
    new_here: bool  # they had no place at this event before
    new_person: bool = False  # nor an account on the website


@transaction.atomic
def add_person(event: Event, who, *, source: str, by, answers: dict | None = None, tell=False) -> Added:
    """Give a place to someone who doesn't sign up by themselves: a teammate, a row of an Excel sheet, someone an organiser
    adds, or someone at the door. Safe to call for someone who has one: their answers are added to the ones they gave.

    who: the person, or what is known about them, as people.finder.find_or_create() takes it. Only what organisers enter
    fills in the blank details of someone who is on the website already.
    tell: email them that they were added, unless they had a place.
    """
    new_person = False
    if not isinstance(who, Person):
        by_organisers = source == Source.IMPORT
        at_the_door = source in (Source.WALK_IN, Source.MANUAL)
        found = find_or_create(**who, fill=by_organisers, source=Person.Source.WALK_IN if at_the_door else Person.Source.IMPORT)
        if found.problem:
            raise RegistrationError(f"{found.problem if by_organisers else found.public_problem}.")
        who, new_person = found.person, found.created
    registration, new_here = register(event=event, person=who, answers=answers, source=source, created_by=by)
    if answers and not new_here:
        save_answers(registration, answers)
    if tell and new_here:
        transaction.on_commit(lambda: notify_added(registration))
    return Added(registration, new_here, new_person)


def save_answers(registration: Registration, answers: dict, *, asked=()) -> None:
    """Keep these answers with the ones somebody gave before. asked: the questions they have just seen, so one of those that
    has no answer now was emptied."""
    kept = {key: answer for key, answer in registration.answers.items() if key not in asked}
    registration.answers = {**kept, **answers}
    registration.form_version = registration.event.form_version
    registration.save(update_fields=["answers", "form_version"])


@transaction.atomic
def cancel(registration: Registration, *, by):
    """Take someone out of an event: their place and their team. Returns the team they left, if they were in one. Whoever was
    marked as here keeps both."""
    registration = Registration.objects.select_for_update().get(pk=registration.pk)
    if registration.is_confirmed:
        if registration.active_checkin():
            if by == registration.person:
                raise RegistrationError("You were already marked as here, so you keep your place.")
            raise RegistrationError(f"{registration.person.display_name} was already marked as here, so they keep their place.")
        registration.status = Registration.Status.CANCELLED
        registration.cancelled_at = timezone.now()
        registration.cancelled_by = by
        registration.save(update_fields=["status", "cancelled_at", "cancelled_by"])
        if registration.takes_seat:
            _release_seat(registration.event)
    return leave_team(registration)


def cancel_all(registrations, *, by) -> tuple[int, list[str]]:
    """Take these people out of the event: how many went, and why the others stayed."""
    gone, stayed = 0, []
    for registration in registrations:
        try:
            cancel(registration, by=by)
        except RegistrationError as exc:
            stayed.append(str(exc))
        else:
            gone += 1
    return gone, stayed


def send_confirmation(registration: Registration) -> None:
    """Nobody needs an email about an event with neither a pass nor a team: their place shows on My events."""
    person, event = registration.person, registration.event
    if not person.email or not (event.has("pass") or event.has("teams")):
        return
    context = {
        "registration": registration,
        "event": event,
        "person": person,
        "pass_url": settings.SITE_URL + registration.get_pass_url(),
        "home_url": settings.SITE_URL + registration.get_home_url(),
        "my_url": settings.SITE_URL + "/me/",
        "club_name": settings.CLUB_NAME,
        "contact_email": settings.CLUB_CONTACT_EMAIL,
    }
    template = "team_confirmation" if event.has("teams") else "registration_confirmation"
    Registration.objects.filter(pk=registration.pk).update(added_email_at=timezone.now())
    enqueue_email(
        to=person.email,
        subject=f"[{settings.CLUB_NAME}] You're registered: {event.title}",
        text=render_to_string(f"email/{template}.txt", context),
        html=render_to_string(f"email/{template}.html", context),
        kind=OutboxEmail.Kind.CONFIRMATION,
        person=person,
    )
