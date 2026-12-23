"""Looking things up about events."""

from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce

from checkin.models import CheckIn
from registrations.models import Registration


def _how_many(rows) -> Coalesce:
    """How many of these rows each event has. A small query of its own, because joining two lists to an event pairs up
    all their rows."""
    return Coalesce(Subquery(rows.filter(event=OuterRef("pk")).order_by().values("event").annotate(n=Count("pk")).values("n")), 0)


def with_counts(events):
    """These events, each with .registered (who has a place) and .checked_in (who was marked as here)."""
    return events.annotate(
        registered=_how_many(Registration.objects.filter(status=Registration.Status.CONFIRMED)),
        checked_in=_how_many(CheckIn.objects.filter(undone_at__isnull=True)),
    )
