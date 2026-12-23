"""My events: the page everyone starts on after signing in."""

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.cache import never_cache

from registrations.selectors import events_of

from .cards import cards_for


@never_cache
@login_required
def my_events(request):
    """What their jobs at events ask of them, then the events they take part in."""
    cards = cards_for(request.user)
    return render(request, "home/my_events.html", {
        "cards": [card for card in cards if not card.over],
        "worked_at": [card for card in cards if card.over][::-1],
        **events_of(request.user),
    })
