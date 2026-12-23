"""Which events someone has work at."""

from django.db.models import Q
from django.shortcuts import get_object_or_404

from events.models import Event

from .models import EventJob
from .parts import FOLLOWS, RUN_EVENT, VOLUNTEER_PARTS
from .rules import check_known, is_admin, must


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
