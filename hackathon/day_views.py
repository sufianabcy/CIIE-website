"""Allocation tools (random, automatic rooms, group moves), the By floor page and whether the faculty are here.

Volunteers use the By floor page; they never see marks. The floor views here carry only "submitted or not" per faculty and
team, for everyone. The students' attendance is in the module attendance.
"""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.models import EventJob
from access.parts import RUN_EVENT
from access.rules import Rights, can, must
from access.selectors import event_for, volunteer_rooms
from attendance.selectors import open_links
from events.models import Event
from judging import allocation
from judging.models import Assignment, Round
from spreadsheets.writing import Book, download
from teams.models import Room, Team

from . import rooms as room_tools
from .models import Attendance


def _round(request, event):
    pk = request.GET.get("round") or request.POST.get("round")
    if pk and str(pk).isdigit():
        return get_object_or_404(Round, pk=pk, event=event)
    return room_tools.default_round(event)


# --- Faculty to teams, then rooms --------------------------------------------------------------


class RandomForm(forms.Form):
    round = forms.ModelChoiceField(queryset=Round.objects.none(), widget=forms.Select(attrs={"class": "form-select"}))
    per_team = forms.IntegerField(label="Faculty per jury", min_value=1, max_value=10, initial=1,
                                  help_text="How many faculty judge each team together.",
                                  widget=forms.NumberInput(attrs={"class": "form-control", "style": "max-width:6rem"}))
    teams_per_jury = forms.IntegerField(label="Teams per jury", min_value=1, max_value=100, required=False,
                                        help_text="Empty: share all teams evenly.",
                                        widget=forms.NumberInput(attrs={"class": "form-control", "style": "max-width:6rem"}))
    every_round = forms.BooleanField(label="Same juries and teams in every round", required=False)
    copy_from = forms.ModelChoiceField(label="Or copy from round", queryset=Round.objects.none(), required=False,
                                       empty_label="No, allocate randomly", widget=forms.Select(attrs={"class": "form-select"}))
    only_unallocated = forms.BooleanField(label="Only teams with no faculty yet in this round", required=False, initial=True)

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["round"].queryset = self.fields["copy_from"].queryset = Round.objects.filter(event=event)


@login_required
@require_POST
def random_allocate(request, slug):
    event = event_for(request.user, slug, "edit_allocations", "judges")
    form = RandomForm(request.POST, event=event)
    if not form.is_valid():
        messages.error(request, "Choose a round and how many faculty per team.")
        return redirect("hackathon_dashboard", slug)
    d = form.cleaned_data
    if d["copy_from"] == d["round"]:
        messages.error(request, "Choose a different round to copy from.")
        return redirect("hackathon_dashboard", slug)
    back = "hackathon_manage_allocations" if request.POST.get("back") == "allocations" else "hackathon_dashboard"
    judges = event.jobs.judges().active().count()
    if not judges:
        messages.error(request, "Add faculty first.")
        return redirect(back, slug)
    if d["copy_from"]:
        made, shared = allocation.copy_teams(d["copy_from"], d["round"]), None
    else:
        others = list(event.rounds.exclude(pk=d["round"].pk)) if d["every_round"] else []
        shared = allocation.share_out([d["round"], *others], min(d["per_team"], judges), in_groups=True, most=d["teams_per_jury"],
                                      again=not d["only_unallocated"])
        made = shared.given
    where = "every round (the same juries and teams)" if d["every_round"] and shared else str(d["round"])
    messages.success(request, f"{made} allocation(s) made in {where}.")
    for note in _what_to_know(shared, d) if shared else []:
        messages.warning(request, note)
    if back == "hackathon_manage_allocations":
        return redirect(back, slug)
    messages.info(request, "Next: assign rooms.")
    return redirect(f"{reverse('hackathon_rooms_plan', args=[slug])}?round={d['round'].pk}")


def _what_to_know(shared, wanted) -> list[str]:
    """What an organiser should know after the teams were shared out among the juries."""
    juries, size, most = len(shared.groups), wanted["per_team"], wanted["teams_per_jury"]
    notes, bigger = [], [jury for jury in shared.groups if len(jury) > size]
    if not shared.given and not shared.short:
        notes.append("Every team already has faculty in this round.")
    if bigger:
        notes.append(f"{sum(map(len, shared.groups))} faculty don't split evenly into juries of {size}, so "
                     f"{len(bigger)} jur{'y has' if len(bigger) == 1 else 'ies have'} {max(map(len, bigger))}.")
    if shared.idle:
        notes.append(f"{len(shared.idle)} jur{'y' if len(shared.idle) == 1 else 'ies'} got no teams: there are enough juries already.")
    if shared.short:
        why = f"{juries} jur{'y' if juries == 1 else 'ies'} × {most} teams isn't enough" if most else "nobody may judge them"
        notes.append(f"{len(shared.short)} team(s) not allocated: {why}. Left: {', '.join(team.name for team in shared.short)}.")
    return notes + [str(refused) for refused in shared.refused]


@never_cache
@login_required
def rooms_plan(request, slug):
    """Preview the automatic room assignment for a round; save only on confirm. Also move whole groups."""
    event = event_for(request.user, slug, block="rooms")
    round_ = _round(request, event)
    can_edit = can(request.user, "edit_teams", event)
    if request.method == "POST":
        must(request.user, "edit_teams", event)
        if request.POST.get("action") == "apply":
            try:
                moved = room_tools.apply_plan(round_)
            except ValidationError as exc:
                for m in exc.messages:
                    messages.error(request, m)
            else:
                messages.success(request, f"Rooms assigned: {moved} team(s) moved. Each faculty member's teams are in one room.")
        elif request.POST.get("action") == "move_group":
            faculty = get_object_or_404(event.jobs.judges(), pk=request.POST.get("faculty"))
            room = get_object_or_404(Room, pk=request.POST.get("room"), event=event)
            try:
                group = room_tools.move_group(round_, faculty, room)
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                messages.success(request, f"Moved {group.size} team(s) of {group.who()} to {room.name}.")
        return redirect(f"{reverse('hackathon_rooms_plan', args=[slug])}?round={round_.pk}")
    plan = room_tools.plan_rooms(round_) if round_ else None
    teams = Prefetch("teams", Team.objects.order_by("name"))
    current = [(room, room.teams.all()) for room in Room.objects.filter(event=event).order_by("block", "floor", "name").prefetch_related(teams)]
    return render(request, "hackathon/rooms_plan.html", {
        "event": event, "round": round_, "rounds": Round.objects.filter(event=event), "plan": plan, "current": current,
        "can_edit": can_edit, "conflicts": allocation.two_rooms(event),
        "faculty": event.jobs.judges().filter(assignments__round=round_).distinct().select_related("person") if round_ else [],
        "rooms": Room.objects.filter(event=event),
    })


# --- By floor --------------------------------------------------------------------------------------


def _may_mark(user, event, round_, faculty) -> bool:
    """Volunteers mark only the faculty who judge in their rooms."""
    rooms = volunteer_rooms(Rights(user, event))
    return rooms is None or Assignment.objects.filter(round=round_, faculty=faculty, team__room_id__in=rooms).exists()


def _floor_context(request, event):
    round_ = _round(request, event)
    block, floor = request.GET.get("block", ""), request.GET.get("floor", "")
    rights = Rights(request.user, event)
    mine = volunteer_rooms(rights)
    data, unroomed = room_tools.floors(event, round_, block, floor, room_ids=mine)
    all_rooms = Room.objects.filter(event=event) if mine is None else Room.objects.filter(pk__in=mine)
    if mine is not None:
        unroomed = []  # other teams are not theirs to see
    return {
        "mine": mine is not None, "has_rooms": mine is None or bool(mine),
        "event": event, "round": round_, "rounds": Round.objects.filter(event=event), "floors": data, "unroomed": unroomed,
        "block": block, "floor": floor,
        "blocks": sorted({r.block for r in all_rooms if r.block}), "floor_choices": sorted({r.floor for r in all_rooms if r.floor}),
        "open_links": open_links(request.user, event),
        "can_faculty_att": rights.can("judge_attendance"),
        "can_progress": rights.can("see_progress"),
        "is_organiser": rights.can(RUN_EVENT),
        "can_floors": rights.can("see_floors"),
    }


@never_cache
@login_required
def by_floor(request, slug):
    event = event_for(request.user, slug, "see_floors", "rooms")
    ctx = _floor_context(request, event)
    template = "hackathon/floors_print.html" if request.GET.get("print") else "hackathon/floors.html"
    return render(request, template, ctx)


@login_required
def by_floor_export(request, slug):
    event = event_for(request.user, slug, "see_floors", "rooms")
    ctx = _floor_context(request, event)
    book = Book()
    rows = []
    for (block, floor), rooms in ctx["floors"]:
        for r in rooms:
            faculty = ", ".join(str(f["faculty"]) for f in r["faculty"])
            for t in r["teams"] or [None]:
                row = [block, floor, r["room"].name, r["room"].capacity, faculty]
                if t is None:
                    rows.append(row + ["", "", "", "", "", "", ""])
                    continue
                came = t["came"]
                progress = ", ".join(f"{f}: {'done' if s else 'pending'}" for f, s in t["progress"]) if ctx["can_progress"] else ""
                rows.append(row + [t["team"].number, t["team"].name, ", ".join(t["members"]), t["team"].project_title, t["team"].category,
                                   f"{came['name']}: {came['here']} of {came['total']}" if came else "Not taken", progress])
    book.add("By floor", ["Block", "Floor", "Room", "Max teams", "Faculty", "Team no", "Team", "Members", "Project", "Category",
                          "Attendance (last taken)", "Marking (done or pending, never marks)"], rows,
             text_columns=["Team no"])
    return download(f"{event.slug}-by-floor.xlsx", book.content())


# --- Whether the faculty are here -----------------------------------------------------------------


@login_required
@require_POST
def attendance_mark(request, slug):
    event = get_object_or_404(Event.objects.with_block("rooms"), slug=slug)
    round_ = get_object_or_404(Round, pk=request.POST.get("round"), event=event)
    present = request.POST.get("present") == "1"
    must(request.user, "judge_attendance", event)
    faculty = get_object_or_404(event.jobs.judges(), pk=request.POST.get("faculty"))
    if not _may_mark(request.user, event, round_, faculty):
        raise PermissionDenied  # not judging in one of their rooms
    room_tools.mark_attendance(round_, request.user, present, faculty=faculty)
    messages.success(request, f"{faculty}: {'present' if present else 'absent'}.")
    return redirect(request.POST.get("next") or f"{reverse('hackathon_floors', args=[slug])}?round={round_.pk}")


@login_required
@require_POST
def attendance_undo(request, slug, pk):
    event = get_object_or_404(Event.objects.with_block("rooms"), slug=slug)
    mark = get_object_or_404(Attendance, pk=pk, round__event=event, team=None)
    must(request.user, "judge_attendance", event)
    if not _may_mark(request.user, event, mark.round, mark.faculty):
        raise PermissionDenied
    try:
        room_tools.undo_attendance(mark, request.user, request.POST.get("reason", ""))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, "Mark undone.")
    return redirect(request.POST.get("next") or f"{reverse('hackathon_floors', args=[slug])}?round={mark.round_id}")


@login_required
def attendance_export(request, slug):
    event = get_object_or_404(Event.objects.with_block("rooms"), slug=slug)
    rights = Rights(request.user, event)
    if not (rights.can("take_attendance") or rights.can("judge_attendance") or rights.can("download")):
        raise PermissionDenied
    book = Book()
    marks = Attendance.objects.filter(round__event=event, team=None).select_related(
        "round", "faculty__person", "marked_by", "undone_by").order_by("round__position", "marked_at")
    mine = volunteer_rooms(rights)
    if mine is not None:  # a volunteer: only the faculty who judge in their rooms
        judging_here = set(Assignment.objects.filter(round__event=event, team__room_id__in=mine).values_list("round_id", "faculty_id"))
        marks = [a for a in marks if (a.round_id, a.faculty_id) in judging_here]

    def row(a):
        return [a.round.name, str(a.faculty), a.faculty.person.employee_id, "Present" if a.present else "Absent", a.marked_by.display_name, a.marked_at]

    headers = ["Round", "Faculty", "Employee ID", "Mark", "Marked by", "Marked at"]
    book.add("Faculty attendance", headers, [row(a) for a in marks if not a.undone_at], text_columns=["Employee ID"])
    book.add("Undone and replaced", [*headers, "Undone by", "Undone at", "Why undone"],
             [[*row(a), a.undone_by.display_name if a.undone_by else "", a.undone_at, a.undo_reason] for a in marks if a.undone_at],
             text_columns=["Employee ID"])
    return download(f"{event.slug}-faculty-attendance.xlsx", book.content())


# --- Volunteers' home ------------------------------------------------------------------------------


@never_cache
@login_required
def volunteer_today(request, slug):
    """A volunteer's start page: straight to their tools, floor filter first."""
    event = get_object_or_404(Event.objects.with_block("rooms"), slug=slug)
    rights = Rights(request.user, event)
    if not rights.is_admin and EventJob.Job.VOLUNTEER not in rights.jobs:
        raise PermissionDenied
    if rights.can(RUN_EVENT):
        return redirect("hackathon_floors", slug)  # organisers see every room
    ctx = _floor_context(request, event)
    ctx["today_only"] = True
    return render(request, "hackathon/floors_print.html" if request.GET.get("print") else "hackathon/floors.html", ctx)
