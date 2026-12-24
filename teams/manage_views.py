"""The pages where organisers look after the teams of an event: all of them, a new one, one with its people, and the rooms.

A hackathon still has pages of its own for these (hackathon/manage_views.py); the lists and the page of one team lead there.
"""

from copy import copy

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import get_text_list
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.models import EventJob
from access.rules import Rights
from access.selectors import event_for
from hackathon.rooms import delete_room, save_team, why_not_move
from people.navigation import next_page
from times.selectors import times_of

from .forms import NewEmptyTeamForm, RoomForm, TeamForm, TeamWorkForm, WhichRoomForm
from .ideas import change_work
from .selectors import locked_reason, not_in_a_team, rules_of, size_limits, teams_with_people, what_teams_lack, work_of
from .services import TeamError, delete_teams, leave, make_leader, make_team, move_to_room, put_in_team, save_room

NAMED = 12  # so many teams are named, before it says how many more there are


def _event(request, slug, block="teams"):
    """The event at this address, for whoever may change its teams."""
    event = event_for(request.user, slug, "edit_teams", block)
    if event.is_hackathon:
        raise Http404
    return event


# --- Every team ---------------------------------------------------------------------------------


@never_cache
@login_required
def teams(request, slug):
    """Every team with its people: to find one, to see what some still lack, and to tick a few that move to a room or go."""
    event = event_for(request.user, slug, block="teams")
    if event.is_hackathon:
        return redirect("hackathon_manage_teams", slug)
    everyone, lacking = teams_with_people(event), what_teams_lack(event)
    for team in everyone:
        team.lacks = [words for words, is_so in lacking.values() if is_so(team)]
    lists = {"": ("All", everyone), **{key: (words, [team for team in everyone if is_so(team)]) for key, (words, is_so) in lacking.items()}}
    show = request.GET.get("show", "")
    if show not in lists:
        show = ""
    return render(request, "teams/teams.html", {
        "event": event, "can": Rights(request.user, event), "teams": lists[show][1], "total": len(everyone), "show": show,
        "lists": [(key, words, len(some)) for key, (words, some) in lists.items() if some or key == show],
        "alone": not_in_a_team(event).count(), "rules": rules_of(event), "locked": locked_reason(event),
    })


@never_cache
@login_required
def team_new(request, slug):
    """A new team, with whoever was ticked for it: the people who are in none yet are listed below its name."""
    event = _event(request, slug)
    alone, ticked = list(not_in_a_team(event)), set(request.POST.getlist("ids"))
    form = NewEmptyTeamForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            team = make_team(event, form.cleaned_data["name"], [place for place in alone if str(place.pk) in ticked])
        except TeamError as exc:
            form.add_error(exc.box if exc.box == "name" else None, str(exc))
        else:
            messages.success(request, f"{team.name} is ready.")
            return redirect("event_team", slug, team.pk)
    return render(request, "teams/new.html", {
        "form": form, "alone": alone, "ticked": ticked, "largest": size_limits(event)[1], "heading": "Make a team", "title": event.title,
        "button": "Make this team", "back_url": reverse("event_teams", args=[slug]), "back_name": "Teams",
    })


# --- One team -----------------------------------------------------------------------------------


def _rounds_of(team) -> list[tuple]:
    """[(a round, when this team is on in it, the names of whoever marks it there)], for what is known of these. An event without
    judges has no rounds, and at most the one time of the team."""
    times, judges = times_of(team), {}
    for sheet in team.assignments.select_related("round", "faculty__person").order_by("faculty__person__full_name"):
        judges.setdefault(sheet.round, []).append(sheet.faculty.person.display_name)
    return [(round_, times.get(round_), judges.get(round_, [])) for round_ in [None, *team.event.rounds.all()] if round_ in times or round_ in judges]


@never_cache
@login_required
def team(request, slug, pk):
    """Everything about one team: its people, what it works on, and where it is."""
    event = event_for(request.user, slug, block="teams")
    if event.is_hackathon:
        return redirect("hackathon_manage_team_edit", slug, pk)
    row = get_object_or_404(event.teams.select_related("problem", "room", "mentor", "idea_by"), pk=pk)
    row.event, rights = event, Rights(request.user, event)
    people, (low, high) = list(row.members.select_related("registration__person")), size_limits(event)
    return render(request, "teams/team.html", {
        "event": event, "can": rights, "team": row, "people": people, "too_few": max(low - len(people), 0), "high": high, "work": work_of(event),
        "alone": list(not_in_a_team(event)) if rights.can("edit_teams") and len(people) < high else [], "rounds": _rounds_of(row),
    })


@login_required
@require_POST
def team_people(request, slug, pk):
    """Somebody comes into a team, leaves it, or leads it."""
    event = _event(request, slug)
    row, action, chosen = get_object_or_404(event.teams, pk=pk), request.POST.get("action"), request.POST.get("chosen", "")
    known = not_in_a_team(event) if action == "add" else row.members.select_related("team", "registration__person")
    found = get_object_or_404(known, pk=chosen if chosen.isdigit() else None)
    name = (found if action == "add" else found.registration).person.display_name
    if action == "add":
        try:
            put_in_team(event, [found], team=row)
        except TeamError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"{name} is in {row.name} now.")
    elif action == "lead":
        make_leader(found)
        messages.success(request, f"{name} leads {row.name} now.")
    elif action == "remove":
        leave(found.registration)
        messages.success(request, f"{name} is not in {row.name} any more.")
    else:
        raise Http404
    return redirect("event_team", slug, pk)


@never_cache
@login_required
def team_details(request, slug, pk):
    """Its name and number, and its room and mentor where the event has them."""
    event = _event(request, slug)
    row = get_object_or_404(event.teams, pk=pk)
    form = TeamForm(request.POST or None, instance=copy(row), event=event)
    if request.method == "POST" and form.is_valid():
        try:
            save_team(form.save(commit=False), by=request.user)
        except TeamError as exc:
            form.add_error(exc.box, str(exc))
        else:
            messages.success(request, "Saved.")
            return redirect("event_team", slug, pk)
    return render(request, "layouts/boxes.html", {"form": form, "heading": "Name and details", "title": row.name,
                                                  "back_url": reverse("event_team", args=[slug, pk]), "back_name": row.name})


@never_cache
@login_required
def team_work(request, slug, pk):
    """An organiser writes down what a team works on, also after its last moment. A hackathon's teams have this page too."""
    event = event_for(request.user, slug, "edit_teams", "teams")
    row = get_object_or_404(event.teams.select_related("problem"), pk=pk)
    row.event = event
    form = TeamWorkForm(request.POST or None, instance=copy(row))
    back = next_page(request) or reverse("event_team", args=[slug, pk])
    if request.method == "POST" and form.is_valid():
        change_work(row, request.user, **form.work)
        messages.success(request, "Saved.")
        return redirect(back)
    return render(request, "layouts/boxes.html", {"form": form, "heading": "What they work on", "title": row.name, "back_url": back})


# --- The ticked teams ----------------------------------------------------------------------------


def _called(teams) -> str:
    return f"{teams[0].name} is" if len(teams) == 1 else f"{len(teams)} teams are"


def _names(teams) -> str:
    more = [f"{len(teams) - NAMED} more"] if len(teams) > NAMED else []
    return get_text_list([team.name for team in teams[:NAMED]] + more, "and")


@login_required
@require_POST
def teams_ticked(request, slug):
    """The ticked teams move to a room, or are deleted. It names them first and asks."""
    event, do = _event(request, slug), request.POST.get("do")
    if do != "delete" and not (do == "room" and event.has("rooms")):
        raise Http404
    ticked = [team for team in teams_with_people(event) if str(team.pk) in request.POST.getlist("ids")]
    if not ticked:
        messages.error(request, "Tick at least one team.")
        return redirect("event_teams", slug)
    if do == "room" and not event.rooms.exists():
        messages.error(request, "There are no rooms yet. Add one first.")
        return redirect("event_rooms", slug)
    sure, from_its_page = request.POST.get("sure") == "1", request.POST.get("from") == "team" and len(ticked) == 1
    form = WhichRoomForm(request.POST if sure else None, event=event) if do == "room" else None
    if sure and do == "delete":
        gone, stay = delete_teams(ticked)
        if gone:
            messages.success(request, f"{_called(gone)} deleted.")
        if stay:
            messages.error(request, f"{_names(stay)} {'has' if len(stay) == 1 else 'have'} judges, so {'it stays' if len(stay) == 1 else 'they stay'}. "
                                    f"Take the judges off {'it' if len(stay) == 1 else 'them'} first.")
        return redirect("event_teams", slug)
    if sure and form.is_valid():
        room = form.room_chosen
        reasons = why_not_move(ticked, room) if room else []
        if not reasons:
            move_to_room(ticked, room)
            messages.success(request, f"{_called(ticked)} in {room or 'no room'} now.")
            return redirect("event_teams", slug)
        for reason in reasons:
            form.add_error(None, reason)
    these = ticked[0].name if len(ticked) == 1 else f"{len(ticked)} teams"
    return render(request, "teams/ticked.html", {
        "do": do, "ticked": ticked, "from_its_page": from_its_page, "form": form, "people": sum(len(team.members.all()) for team in ticked),
        "heading": f"Delete {these}?" if do == "delete" else f"A room for {these}", "title": event.title,
        "lead": f"{_names(ticked)}." if len(ticked) > 1 else "", "button": "Yes, delete" if do == "delete" else "Move to this room",
        "back_url": reverse("event_team", args=[slug, ticked[0].pk]) if from_its_page else reverse("event_teams", args=[slug]),
        "back_name": ticked[0].name if from_its_page else "Teams",
    })


# --- Rooms --------------------------------------------------------------------------------------


@never_cache
@login_required
def rooms(request, slug):
    """Every room with its teams, and the boxes for one more."""
    event = event_for(request.user, slug, block="rooms")
    if event.is_hackathon:
        return redirect("hackathon_manage_rooms", slug)
    rights = Rights(request.user, event)
    form = RoomForm(request.POST or None, event=event)
    if request.method == "POST":
        if not rights.can("edit_teams"):
            raise PermissionDenied
        if form.is_valid():
            try:
                room = save_room(form.save(commit=False))
            except TeamError as exc:
                form.add_error(exc.box, str(exc))
            else:
                messages.success(request, f"{room.name} is on the list.")
                return redirect("event_rooms", slug)
    volunteers = Prefetch("volunteers", EventJob.objects.select_related("person"))
    return render(request, "teams/rooms.html", {
        "event": event, "can": rights, "form": form, "rooms": event.rooms.order_by("block", "floor", "name").prefetch_related("teams", volunteers),
        "without": event.teams.filter(room=None).count(),
    })


@never_cache
@login_required
def room(request, slug, pk):
    event = _event(request, slug, "rooms")
    row = get_object_or_404(event.rooms, pk=pk)
    form = RoomForm(request.POST or None, instance=copy(row), event=event)
    if request.method == "POST" and form.is_valid():
        try:
            save_room(form.save(commit=False))
        except TeamError as exc:
            form.add_error(exc.box, str(exc))
        else:
            messages.success(request, "Saved.")
            return redirect("event_rooms", slug)
    return render(request, "teams/room.html", {"form": form, "room": row, "heading": f"Room {row.name}", "title": event.title,
                                               "back_url": reverse("event_rooms", args=[slug]), "back_name": "Rooms"})


@login_required
@require_POST
def room_delete(request, slug, pk):
    event = _event(request, slug, "rooms")
    row = get_object_or_404(event.rooms, pk=pk)
    try:
        delete_room(row)
    except TeamError as why:
        messages.error(request, str(why))
        return redirect("event_room", slug, pk)
    messages.success(request, f"{row.name} is deleted.")
    return redirect("event_rooms", slug)
