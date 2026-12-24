"""The judging of an ideathon, a pitching day or any other event with judges, for those who run it: its rounds, each with a
mark sheet, which judge marks which team, the marks, and which teams go on to the next round. A hackathon still has pages of
its own for this (manage_views.py and views.py)."""

from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import get_text_list
from django.views.decorators.cache import never_cache

from access.rules import Rights
from access.selectors import event_for
from teams.models import team_number_order

from . import judging, rubric
from .judging_forms import RoundForm, ShareOutForm, SheetsForm, mark_sheet
from .models import Assignment, Round
from .selectors import events_to_copy_from, rounds_with_counts, standings


def _address(event, name, *args) -> str:
    return reverse(f"hackathon_manage_{name}", args=[event.slug, *args])


# --- Rounds -----------------------------------------------------------------------------------------


def _may_add_a_round(event, rounds) -> bool:
    return event.has("rounds") or not rounds


def rounds(request, event):
    rights, rows = Rights(request.user, event), rounds_with_counts(event)
    return render(request, "hackathon/rounds.html", {
        "event": event, "can": rights, "rounds": rows, "may_add": rights.can("edit_rounds") and _may_add_a_round(event, rows),
        "stops_teams": rubric.eliminating(event),
        "others": events_to_copy_from(event, request.user).exclude(rounds=None) if not rows and rights.can("manage_fields") else [],
    })


def round_page(request, event, pk=None):
    """A round and its mark sheet, which nobody changes any more once marks are given (an admin can unlock it)."""
    rights = Rights(request.user, event)
    if pk:
        round_ = get_object_or_404(Round, pk=pk, event=event)
    elif _may_add_a_round(event, event.rounds.all()):
        last = event.rounds.aggregate(last=Max("position"))["last"] or 0
        round_ = Round(event=event, position=last + 1, name=f"Round {last + 1}")
    else:
        raise Http404
    locked = pk is not None and rubric.is_locked(round_)
    if request.method == "POST" and request.POST.get("action") == "unlock" and locked:
        return _unlock(request, rights, round_)
    may_change_sheet = rights.can("manage_fields") and not locked
    form = RoundForm(request.POST or None, instance=round_, for_judges=may_change_sheet, releases=rights.can("publish"))
    sheet = mark_sheet(round_, request.POST or None) if may_change_sheet else None
    if request.method == "POST" and form.is_valid() and (sheet is None or sheet.is_valid()):
        try:
            _save_round(form, sheet)
        except IntegrityError:  # the button was pressed twice in the same moment
            messages.info(request, "This round is saved already.")
        else:
            messages.success(request, f"Saved {round_.name}.")
        return redirect("hackathon_manage_rounds", event.slug)
    return render(request, "hackathon/round.html", {
        "event": event, "can": rights, "round": round_, "form": form, "sheet": sheet, "locked": locked,
        "together": round_.out_of if pk else 0, "may_delete": bool(pk) and not round_.assignments.exists(),
    })


@transaction.atomic
def _save_round(form, sheet) -> None:
    round_ = form.save()
    if sheet is not None:
        sheet.save()
        rubric.set_total(Round.objects.get(pk=round_.pk))


def _unlock(request, rights, round_):
    if not rights.is_admin:
        raise PermissionDenied
    round_.rubric_unlocked = True
    round_.save(update_fields=["rubric_unlocked"])
    messages.warning(request, f"The mark sheet of {round_.name} can be changed now. That also changes the marks that were given on it.")
    return redirect("hackathon_manage_round_edit", round_.event.slug, round_.pk)


def sheet_settings(request, event):
    """The few things that go for all the mark sheets. manage_views.rubric_settings has every one of them."""
    form = SheetsForm(request.POST or None, instance=rubric.settings_for(event))
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Saved.")
        return redirect("hackathon_manage_rounds", event.slug)
    return render(request, "hackathon/sheet_settings.html", {"event": event, "form": form})


# --- Who marks which team ---------------------------------------------------------------------------


def _chosen_round(request, rounds) -> Round | None:
    """The one in the address, or the one that is on or comes next."""
    asked = request.GET.get("round")
    ahead = [round_ for round_ in rounds if round_.state != "closed"]
    return next((round_ for round_ in rounds if str(round_.pk) == asked), None) or (ahead or rounds[-1:] or [None])[0]


def who_marks(request, event):
    """The judges, each with their teams in a round, and one button that shares the teams out."""
    rights, all_rounds = Rights(request.user, event), list(event.rounds.all())
    round_, teams = _chosen_round(request, all_rounds), event.teams.count()
    judges = list(event.jobs.judges().select_related("person"))
    working = [judge for judge in judges if judge.is_active]
    form = ShareOutForm(request.POST or None, judges=len(working), rounds=len(all_rounds)) if round_ and working and teams else None
    if request.method == "POST":
        if not rights.can("edit_allocations"):
            raise PermissionDenied
        if form and form.is_valid():
            _share_out(request, event, all_rounds if form.cleaned_data.get("every_round") else [round_], form.cleaned_data["per_team"])
            return redirect(f"{_address(event, 'allocations')}?round={round_.pk}")
    theirs = defaultdict(list)
    for assignment in rubric.sheets_of(round_).select_related("team") if round_ else []:
        theirs[assignment.faculty_id].append(assignment)
    rows = [(judge, sorted(theirs[judge.pk], key=lambda assignment: team_number_order(assignment.team)),
             sum(assignment.is_submitted for assignment in theirs[judge.pk])) for judge in judges if judge.is_active or judge.pk in theirs]
    return render(request, "hackathon/who_marks.html", {
        "event": event, "can": rights, "teams": teams, "judges": working, "rounds": all_rounds, "round": round_, "form": form,
        "rows": rows, "given": any(theirs.values()),
        "alone": sorted(judging.without_a_judge(round_), key=team_number_order) if form else [],
    })


def _share_out(request, event, rounds, per_team) -> None:
    given, short = judging.share_out(event, rounds, per_team)
    if short:
        names = get_text_list([team.name for team in short], "and")
        messages.warning(request, f"Too few judges may mark {names}: nobody marks a team that they guide or are in.")
    if given:
        messages.success(request, "Done. Every judge has about as many teams.")
    elif not short:
        messages.info(request, "Nothing changed: every team has that many judges already.")


@never_cache
@login_required
def judge_teams(request, slug, pk):
    """Tick the teams that one judge marks in a round, or in all of them."""
    event = event_for(request.user, slug, "edit_allocations", "judges")
    judge = get_object_or_404(event.jobs.judges().active().select_related("person"), pk=pk)
    all_rounds = list(event.rounds.all())
    round_ = _chosen_round(request, all_rounds)
    if event.has("rooms") or round_ is None:  # where the teams have rooms, a judge gets the teams of one room
        raise Http404
    teams = sorted(judging.eligible_teams(round_), key=team_number_order)
    given, others = defaultdict(dict), defaultdict(list)
    for assignment in Assignment.objects.filter(round__event=event).select_related("faculty__person").prefetch_related("scores"):
        if assignment.faculty_id == judge.pk:
            given[assignment.round_id][assignment.team_id] = assignment
        elif assignment.round_id == round_.pk:
            others[assignment.team_id].append(assignment.faculty.person.display_name)
    now = given[round_.pk]
    marked = {team: assignment for team, assignment in now.items() if assignment.scores.all()}
    back = f"{_address(event, 'allocations')}?round={round_.pk}"
    if request.method == "POST":
        ticked = [team for team in teams if str(team.pk) in request.POST.getlist("teams") or team.pk in marked]
        _set_teams(request, judge, all_rounds if request.POST.get("every_round") else [round_], ticked)
        return redirect(back)
    closed = judging.closed_to(judge)
    return render(request, "hackathon/judge_teams.html", {
        "event": event, "can": Rights(request.user, event), "judge": judge, "round": round_, "rounds": all_rounds, "back": back,
        "every_round": all(set(given[other.pk]) in (set(), set(now)) for other in all_rounds),
        "rows": [{"team": team, "ticked": team.pk in now, "marked": marked.get(team.pk), "closed": closed.get(team.pk, ""),
                  "others": others[team.pk]} for team in teams],
    })


def _set_teams(request, judge, rounds, teams) -> None:
    for round_ in rounds:
        if stay := judging.set_teams(judge, round_, teams):
            names = get_text_list([team.name for team in stay], "and")
            messages.warning(request, f"{round_.name}: {names} stayed, because this judge has given them marks there.")
    messages.success(request, f"Saved the teams of {judge.person.display_name}.")


# --- The marks, and who goes on ---------------------------------------------------------------------


def marks(request, event):
    """The teams of a round, the best first, each with the mark sheets of its judges."""
    all_rounds = list(event.rounds.all())
    marked = [round_ for round_ in all_rounds if round_.assignments.filter(submitted_at__isnull=False).exists()]
    asked = request.GET.get("round")
    round_ = next((round_ for round_ in all_rounds if str(round_.pk) == asked), None) or (marked[-1:] or all_rounds[:1] or [None])[0]
    rows = standings(round_) if round_ else []
    return render(request, "hackathon/standings.html", {
        "event": event, "can": Rights(request.user, event), "rounds": all_rounds, "round": round_, "rows": rows,
        "missing": sum(len(row.missing) for row in rows), "decided": bool(round_) and round_.outcomes.exists(),
        "next_round": rubric.next_round(round_) if round_ and marked and rubric.eliminating(event) else None,
    })


def who_goes_on(request, event, round_):
    """Tick the teams of a round that go on to the next one. The teams see it on their own page as soon as it is saved."""
    rows, following = standings(round_), rubric.next_round(round_)
    if following is None or not rubric.eliminating(event):
        raise Http404
    decided = dict(round_.outcomes.values_list("team", "advanced"))
    if request.method == "POST":
        teams = [row.team for row in rows if str(row.team.pk) in request.POST.getlist("advance")]
        if teams:
            rubric.decide(round_, [row.team for row in rows], teams, by=request.user)
            messages.success(request, f"{len(teams)} of {len(rows)} teams go on to {following.name}. The teams see it on their own page.")
            return redirect("hackathon_manage_rounds", event.slug)
        messages.error(request, "Tick the teams that go on first.")
    has_rule = round_.min_total is not None or round_.key_criterion_id
    for row in rows:
        fits, row.why = rubric.meets_rule(round_, row.score)
        row.ticked = decided.get(row.team.pk, bool(has_rule and fits))
    return render(request, "hackathon/who_goes_on.html", {
        "event": event, "round": round_, "next_round": following, "rows": rows, "decided": decided,
        "missing": sum(len(row.missing) for row in rows), "ticked": sum(row.ticked for row in rows),
    })
