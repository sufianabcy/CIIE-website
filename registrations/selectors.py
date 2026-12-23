"""Looking things up about who takes part in what."""

from django.utils import timezone

from events.models import Event
from results.models import Result

from .models import Registration


def events_of(person) -> dict:
    """What someone takes part in: the next event, the others that are coming, the ones behind them, and their results.
    With nothing ahead, a few events they could join."""
    now = timezone.now()
    registrations = Registration.objects.filter(person=person).select_related("event").prefetch_related("checkins").order_by("event__starts_at")
    ahead = [r for r in registrations if r.is_confirmed and r.event.ends_at >= now]
    return {
        "next_up": ahead[0] if ahead else None,
        "upcoming": ahead[1:],
        "past": [r for r in registrations if not r.is_confirmed or r.event.ends_at < now][::-1],
        "results": Result.objects.filter(registration__person=person, status=Result.Status.PUBLISHED).select_related("event"),
        "suggestions": [] if ahead else Event.objects.public().upcoming()[:3],
    }
