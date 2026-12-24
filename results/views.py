"""The winners of an event: someone chooses them, and someone else puts them on the event's page."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.rules import can
from access.selectors import event_for
from judging.selectors import deciding_rounds, first_places, missing_sheets

from . import services
from .forms import Prizes
from .selectors import entrants, prizes

USUAL = ["1st place", "2nd place", "3rd place"]


def _event(request, slug):
    return event_for(request.user, slug, "edit_event", "winners")


@never_cache
@login_required
def winners(request, slug):
    event = _event(request, slug)
    chosen = prizes(event)
    if not chosen:
        return redirect("event_winners_choose", slug)
    waiting = [result for prize in chosen for result in prize.results if result.status == result.Status.DRAFT]
    return render(request, "results/winners.html", {
        "event": event, "prizes": chosen, "is_shown": all(prize.is_shown for prize in chosen),
        "chosen_by": waiting[0].drafted_by if waiting else None, "may_show": all(result.drafted_by != request.user for result in waiting),
    })


@never_cache
@login_required
def choose(request, slug):
    event = _event(request, slug)
    who, chosen, best, rounds = entrants(event), prizes(event), {}, []
    if chosen:
        keys = {frozenset(one.pk for one in registrations): key for key, (_, registrations) in who.items()}
        initial = [{"name": prize.name, "winner": keys.get(frozenset(result.registration_id for result in prize.results), "")} for prize in chosen]
    else:
        rounds = deciding_rounds(event) if can(request.user, "see_marks", event) else []
        best = first_places(event, len(USUAL)) if rounds else {}
        alone = {place: f"team-{teams[0].pk}" for place, teams in best.items() if len(teams) == 1}  # a person decides between the others
        initial = [{"name": name, "winner": alone.get(place, "")} for place, name in enumerate(USUAL, start=1)]
    form = Prizes(request.POST or None, initial=initial, prefix="prize",
                  form_kwargs={"winners": [(key, name) for key, (name, _) in who.items()]})
    if request.method == "POST" and form.is_valid():
        if services.choose(event, [(name, who[key][1]) for name, key in form.chosen], by=request.user):
            messages.success(request, "Saved. Now someone else looks at them once more.")
        return redirect("event_home" if not form.chosen else "event_winners", slug)
    return render(request, "results/choose.html", {
        "event": event, "form": form, "who": who, "chosen": chosen, "from_rounds": rounds, "missing": missing_sheets(rounds),
        "same_marks": [teams for teams in best.values() if len(teams) > 1],
    })


@login_required
@require_POST
def show(request, slug):
    event = _event(request, slug)
    try:
        services.show(event, by=request.user)
    except services.SameEyes:
        messages.error(request, "You chose these winners yourself. Another organiser or an admin has to look at them.")
    else:
        messages.success(request, "The winners are on the event's page.")
    return redirect("event_winners", slug)


@login_required
@require_POST
def hide(request, slug):
    event = _event(request, slug)
    services.hide(event)
    messages.success(request, "The winners are not on the event's page any more.")
    return redirect("event_winners", slug)
