"""Looking things up about teams and who is in them."""

from django.db.models import Count, Q
from django.shortcuts import get_object_or_404

from events.models import Event
from hackathon.models import Team, team_number_order
from registrations.models import Registration


def teams_in_order(event) -> list[Team]:
    """The teams of an event, each with its .size: those with a number first, 2 before 10, then the others by name."""
    return sorted(Team.objects.filter(event=event).annotate(size=Count("members")), key=team_number_order)


def own_place(person, slug) -> Registration:
    """The place that someone has at an event with teams, or a 404. A draft is hidden from everyone who takes part in it."""
    return get_object_or_404(
        Registration.objects.select_related("event__kind", "person"), ~Q(event__status=Event.Status.DRAFT),
        event__slug=slug, event__blocks__contains=["teams"], person=person, status=Registration.Status.CONFIRMED,
    )
