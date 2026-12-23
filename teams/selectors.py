"""Looking things up for someone who is in a team."""

from django.db.models import Q
from django.shortcuts import get_object_or_404

from events.models import Event
from registrations.models import Registration


def own_place(person, slug) -> Registration:
    """The place that someone has at an event with teams, or a 404. A draft is hidden from everyone who takes part in it."""
    return get_object_or_404(
        Registration.objects.select_related("event__kind", "person"), ~Q(event__status=Event.Status.DRAFT),
        event__slug=slug, event__blocks__contains=["teams"], person=person, status=Registration.Status.CONFIRMED,
    )
