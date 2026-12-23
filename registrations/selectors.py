"""Looking things up about who takes part in what."""

from django.utils import timezone

from events.models import Event
from results.models import Result

from .models import Registration

Status = Event.Status


def _places_of(person):
    """Someone's places at events, whether they signed up themselves or the organisers added them. A draft is still hidden from
    everyone who only takes part in it."""
    return (Registration.objects.filter(person=person).exclude(event__status=Status.DRAFT)
            .select_related("event__kind").prefetch_related("checkins").order_by("event__starts_at"))


def coming_up(person):
    """Their places at events that are still to come, the next one first."""
    return (_places_of(person).filter(status=Registration.Status.CONFIRMED, event__ends_at__gte=timezone.now())
            .exclude(event__status=Status.CANCELLED))


def events_of(person) -> dict:
    """What someone takes part in: the next event, the others that are coming, the ones behind them, and their results.
    With nothing ahead, a few events they could join."""
    ahead = list(coming_up(person))
    return {
        "next_up": ahead[0] if ahead else None,
        "upcoming": ahead[1:],
        "past": _places_of(person).exclude(pk__in=[place.pk for place in ahead]).reverse(),
        "results": Result.objects.filter(registration__person=person, status=Result.Status.PUBLISHED).select_related("event"),
        "suggestions": [] if ahead else Event.objects.public().upcoming()[:3],
    }
