"""When each team is on: the pages where organisers give the teams their times and move them on the day, and the same list for
whoever helps, to read or to print."""

from copy import copy

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.parts import RUN_EVENT
from access.rules import Rights
from access.selectors import event_for
from events.models import Event
from hackathon.judging import without_a_judge
from hackathon.selectors import volunteer_rooms
from teams.selectors import fetch_people

from . import services
from .forms import GiveTimesForm, MoveForm, PlaceForm, SwapForm, TimeForm
from .models import TeamTime
from .selectors import clashes, queues, round_to_plan, rounds_with_times, teams_to_plan, times_in, without_a_time
from .services import TimesError


def _event_and_round(request, slug, right="edit_teams"):
    """The event, and the round in the address. TeamTime.round is empty at an event without judges."""
    event = event_for(request.user, slug, right, "times")
    return event, round_to_plan(event, request.GET.get("round"))


def _back_to_times(event, round_) -> str:
    return reverse("event_times", args=[event.slug]) + (f"?round={round_.pk}" if round_ else "")


def _teams(number) -> str:
    return f"{number} team{'' if number == 1 else 's'}"


# --- For the organisers ---------------------------------------------------------------------------


@never_cache
@login_required
def times(request, slug):
    """Place by place, the teams one after another, with what doesn't fit and who has no time yet."""
    event, round_ = _event_and_round(request, slug, RUN_EVENT)
    planned = queues(event, round_)
    in_order = sorted((turn.time for queue in planned for turn in queue.turns), key=lambda time: time.starts_at)
    days = [timezone.localtime(time.starts_at).date() for time in in_order]
    return render(request, "times/times.html", {
        "event": event, "can": Rights(request.user, event), "rounds": rounds_with_times(event), "round": round_, "queues": planned,
        "clashes": clashes(event, round_, planned), "rest": without_a_time(event, round_), "needs_a_round": event.has("judges") and round_ is None,
        "move": MoveForm(times=in_order) if in_order else None, "today": timezone.localdate() in days, "several_days": len(set(days)) > 1,
    })


@never_cache
@login_required
def give(request, slug):
    """Every team gets a time at once."""
    event, round_ = _event_and_round(request, slug)
    if event.has("judges") and round_ is None:
        return redirect("event_times", slug)
    form = GiveTimesForm(request.POST or None, event=event, round_=round_)
    if request.method == "POST" and form.is_valid():
        try:
            given = services.give_times(event, round_, **form.how)
        except TimesError as why:
            form.add_error(None, str(why))
        else:
            _say_how_it_went(request, given, form.how["places"])
            return redirect(_back_to_times(event, round_))
    has_times = times_in(event, round_).exists()
    return render(request, "times/give.html", {
        "event": event, "round": round_, "form": form, "heading": "Give every team a time", "title": f"{event.title} · {round_}" if round_ else event.title,
        "teams": len(teams_to_plan(event, round_)), "without_judges": without_a_judge(round_).count() if round_ else 0, "has_times": has_times,
        "button": "Give them new times" if has_times else "Give them their times",
        "back_url": _back_to_times(event, round_), "back_name": "Times",
    })


def _say_how_it_went(request, given, places) -> None:
    first, last = min(time.starts_at for time in given), max(time.ends_at for time in given)
    messages.success(request, f"{_teams(len(given))}, from {_clock(first)} to {_clock(last)}.")
    turns = len({time.starts_at for time in given})
    if len(places) > 1 and turns > -(-len(given) // len(places)):
        messages.info(request, "Some places are empty for a while, because the judges of the next team are with another one then. "
                               "With judges of its own for each place, it goes faster.")


def _clock(moment) -> str:
    return date_format(timezone.localtime(moment), "g:i A")


@login_required
@require_POST
def give_the_rest(request, slug):
    """The teams that came later get a time after the last one."""
    event, round_ = _event_and_round(request, slug)
    try:
        given = services.give_the_rest(event, round_)
    except TimesError as why:
        messages.error(request, str(why))
    else:
        if given:
            messages.success(request, f"{_teams(len(given))} more, until {_clock(max(time.ends_at for time in given))}.")
    return redirect(_back_to_times(event, round_))


@login_required
@require_POST
def move(request, slug):
    """Things take longer: from one team on, everybody is on later. Or earlier."""
    event, round_ = _event_and_round(request, slug)
    form = MoveForm(request.POST, times=list(times_in(event, round_)))
    if not form.is_valid():
        messages.error(request, "Choose a team, and how many minutes.")
        return redirect(_back_to_times(event, round_))
    way, minutes = "earlier" if request.POST.get("way") == "earlier" else "later", form.cleaned_data["minutes"]
    moved = services.move_from(form.first_chosen, -minutes if way == "earlier" else minutes, everywhere=form.cleaned_data.get("everywhere", True))
    messages.success(request, f"{_teams(moved)} {'is' if moved == 1 else 'are'} on {minutes} minute{'' if minutes == 1 else 's'} {way} now. "
                              "They see it on their own page.")
    return redirect(_back_to_times(event, round_))


@never_cache
@login_required
def place(request, slug):
    """Everyone who would be on in one place is on in another."""
    event, round_ = _event_and_round(request, slug)
    old = request.GET.get("place", "")
    there = times_in(event, round_).filter(place=old).count() if old else 0
    if not there:
        raise Http404
    form = PlaceForm(request.POST or None, initial={"place": old})
    if request.method == "POST" and form.is_valid():
        services.rename_place(event, round_, old, form.cleaned_data["place"])
        messages.success(request, f"{_teams(there)} {'is' if there == 1 else 'are'} on in {form.cleaned_data['place']} now.")
        return redirect(_back_to_times(event, round_))
    return render(request, "layouts/boxes.html", {
        "form": form, "heading": old, "title": event.title, "lead": f"{_teams(there)} {'is' if there == 1 else 'are'} on here.",
        "back_url": _back_to_times(event, round_), "back_name": "Times",
    })


@login_required
@require_POST
def clear(request, slug):
    event, round_ = _event_and_round(request, slug)
    services.take_away(event, round_)
    messages.success(request, "No team has a time any more.")
    return redirect(_back_to_times(event, round_))


@never_cache
@login_required
def team_time(request, slug, team_id):
    """The time of one team: change it by hand, or swap it with another team."""
    event, round_ = _event_and_round(request, slug)
    team = next((team for team in teams_to_plan(event, round_) if team.pk == team_id), None)
    if team is None or event.has("judges") and round_ is None:
        raise Http404
    all_times = list(times_in(event, round_))
    now = next((time for time in all_times if time.team_id == team_id), None)
    swaps = request.POST.get("do") == "swap"
    form = TimeForm(request.POST if request.method == "POST" and not swaps else None, instance=copy(now) or TeamTime(team=team, round=round_), event=event)
    swap = SwapForm(request.POST if swaps else None, time=now, times=all_times) if now and len(all_times) > 1 else None
    if swaps and swap and swap.is_valid():
        services.swap(now, swap.other_chosen)
        messages.success(request, f"{team.name} is on at {_clock(now.starts_at)} now, and {swap.other_chosen.team.name} at {_clock(swap.other_chosen.starts_at)}.")
        return redirect(_back_to_times(event, round_))
    if request.method == "POST" and not swaps and form.is_valid():
        try:
            services.save_time(form.save(commit=False))
        except TimesError as why:
            messages.error(request, str(why))
        else:
            messages.success(request, f"{team.name} is on at {_clock(form.instance.starts_at)}.")
            return redirect(_back_to_times(event, round_))
    return render(request, "times/team.html", {
        "event": event, "round": round_, "team": team, "form": form, "swap": swap, "heading": f"When {team.name} is on",
        "title": f"{event.title} · {round_}" if round_ else event.title, "back_url": _back_to_times(event, round_), "back_name": "Times",
    })


# --- For everyone who helps -----------------------------------------------------------------------


@never_cache
@login_required
def order(request, slug):
    """The same list to read or to print, for the organisers and the volunteers. Who looks after rooms sees the teams there."""
    event = get_object_or_404(Event, slug=slug)
    rights = Rights(request.user, event)
    if not event.has("times"):
        raise Http404
    if not (rights.can(RUN_EVENT) or rights.can("take_attendance")):
        raise PermissionDenied
    round_ = round_to_plan(event, request.GET.get("round"))
    planned = queues(event, round_, volunteer_rooms(rights) if event.has("rooms") else None)
    fetch_people([turn.time.team for queue in planned for turn in queue.turns])
    return render(request, "times/order.html", {
        "event": event, "can": rights, "rounds": rounds_with_times(event), "round": round_, "queues": planned, "printed_at": timezone.now(),
    })
