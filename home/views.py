"""The two pages that put every module's part together: My events, where everyone starts after signing in, and the page of one
event for whoever runs it."""

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache

from access.rules import Rights
from access.selectors import event_for
from events.models import Event
from events.selectors import places
from events.services import needs_a_yes
from registrations.selectors import events_of
from times.selectors import next_time_of

from .cards import cards_for
from .exports import files_for
from .stops import coming_later, stops_of


@never_cache
@login_required
def my_events(request):
    """What their jobs at events ask of them, then the events they take part in."""
    cards, takes_part = cards_for(request.user), events_of(request.user)
    for place in filter(None, [takes_part["next_up"], *takes_part["upcoming"]]):
        place.team_time = next_time_of(place)
    return render(request, "home/my_events.html", {
        "cards": [card for card in cards if not card.over],
        "worked_at": [card for card in cards if card.over][::-1],
        **takes_part,
    })


@never_cache
@login_required
def event_home(request, slug):
    """One event with everything that belongs to it, in the order in which it happens."""
    event = event_for(request.user, slug)
    rights = Rights(request.user, event)
    return render(request, "home/event.html", {
        "event": event, "can": rights, "stops": stops_of(event, rights), "later": coming_later(event), "files": files_for(event, rights),
        "needs_a_yes": needs_a_yes(event, request.user), "have_a_place": places(event).exists(),
    })


@login_required
def event_by_number(request, pk):
    """From the old address of an event, which had its number, to its page. Tells the name only to those who may open it."""
    event = event_for(request.user, get_object_or_404(Event, pk=pk).slug)
    return redirect("event_home", event.slug)
