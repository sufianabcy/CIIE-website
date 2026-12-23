"""Which events someone has work at, which parts of the site that opens for them, and whose password is theirs alone."""

from collections import defaultdict

from django.db.models import Q
from django.shortcuts import get_object_or_404

from events.models import Event
from people.models import Person

from .models import EventJob
from .parts import FOLLOWS, RUN_EVENT, VOLUNTEER_PARTS
from .rules import Rights, check_known, is_admin, must


def events_where(person, action: str = RUN_EVENT):
    """The events at which can(person, action, event) is true."""
    check_known(action)
    if not person.is_authenticated:
        return Event.objects.none()
    if is_admin(person):
        return Event.objects.all()
    allowed = Q(job=EventJob.Job.ORGANISER)
    if action != RUN_EVENT:
        allowed &= Q(parts__contains=[FOLLOWS.get(action, action)])
    if action in VOLUNTEER_PARTS:
        allowed |= Q(job=EventJob.Job.VOLUNTEER, parts__contains=[action])
    return Event.objects.filter(pk__in=person.jobs.current().filter(allowed).values("event"))


def event_for(person, slug: str, action: str = RUN_EVENT, kind: str = "") -> Event:
    """The event at this address, for a page that needs this right there. Refuses the page when they don't have it."""
    event = get_object_or_404(Event, slug=slug, **({"kind": kind} if kind else {}))
    must(person, action, event)
    return event


def with_rights(person, events) -> list[Event]:
    """These events, each with .can: what this person may do there. One look at the jobs, however many events there are."""
    events = list(events)
    jobs = defaultdict(list)
    for row in person.jobs.current().filter(event__in=events):
        jobs[row.event_id].append(row)
    for event in events:
        event.can = Rights(person, event, jobs[event.pk])
    return events


def own_password_only(people, by) -> dict[int, str]:
    """{person id: why} for those of these people who don't get a new password from this person.

    A new password is a way into everything its owner may do. So nobody makes one for an admin or for themselves, and only
    an admin makes one for someone who runs or helps at an event.
    """
    ids = [person.pk for person in people]
    kept = {}
    if not is_admin(by):
        helps = EventJob.objects.filter(job__in=(EventJob.Job.ORGANISER, EventJob.Job.VOLUNTEER)).values("person")
        bigger = Person.objects.filter(Q(is_staff=True) | Q(pk__in=helps), pk__in=ids)
        kept.update(dict.fromkeys(bigger.values_list("pk", flat=True), "has a bigger role, so only an admin can reset their login"))
    admins = Person.objects.admins().filter(pk__in=ids)
    kept.update(dict.fromkeys(admins.values_list("pk", flat=True), "is an admin, who changes their own password"))
    kept[by.pk] = "that's you; change your own password from your profile"
    return kept


class Work:
    """The parts of the site that someone's jobs open now: for the menus, and for the page they start on."""

    def __init__(self, person):
        admin = is_admin(person)
        jobs = list(person.jobs.current().values_list("job", "event__kind", "parts")) if person.is_authenticated else []
        self.judges = any(job == EventJob.Job.JUDGE for job, _, _ in jobs)
        volunteers_at = {kind for job, kind, _ in jobs if job == EventJob.Job.VOLUNTEER}
        self.has_hackathon_rooms = Event.Kind.HACKATHON in volunteers_at
        self.runs_events = admin or any(job == EventJob.Job.ORGANISER for job, _, _ in jobs) or bool(volunteers_at - {Event.Kind.HACKATHON})
        self.edits_events = admin or any(job == EventJob.Job.ORGANISER and "edit_event" in parts for job, _, parts in jobs)
