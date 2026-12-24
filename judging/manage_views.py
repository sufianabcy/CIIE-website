"""The judging of an event, for those who run it: its rounds, each with a mark sheet, which judge marks which team, the marks,
and which teams go on to the next round.

A hackathon still has pages of its own for these (hackathon/manage_views.py and views.py), so most of these lead there. Only the
page that changes the marks of a judge is the same for all.
"""

from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import get_text_list
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.parts import RUN_EVENT
from access.rules import Rights, must
from access.selectors import event_for
from teams.models import team_number_order

from . import allocation, rubric, services
from .forms import ChangeMarksForm, RoundForm, ShareOutForm, SheetsForm, mark_sheet
from .models import Assignment, Round
from .selectors import chosen_round, deciding_rounds, events_to_copy_from, missing_sheets, ranking, rounds_with_counts, standings


def _event(request, slug, right=RUN_EVENT, block="judges"):
    """The event at this address, for whoever has this right there. For what only the pages of the other kinds do."""
    event = event_for(request.user, slug, right, block)
    if event.is_hackathon:
        raise Http404
    return event


# --- Rounds -----------------------------------------------------------------------------------------


def _may_add_a_round(event, rounds) -> bool:
    return event.has("rounds") or not rounds


@never_cache
@login_required
def rounds(request, slug):
    """The rounds of an event: when each one is, its mark sheet, and how many of those are in."""
    event = event_for(request.user, slug, block="judges")
    if event.is_hackathon:
        return redirect("hackathon_manage_rounds", slug)
    rights, rows = Rights(request.user, event), rounds_with_counts(event)
    if request.method == "POST":
        return _use_those_of_another(request, event, rights)
    return render(request, "judging/rounds.html", {
        "event": event, "can": rights, "rounds": rows, "may_add": rights.can("edit_rounds") and _may_add_a_round(event, rows),
        "stops_teams": rubric.eliminating(event),
        "others": events_to_copy_from(event, request.user).exclude(rounds=None) if not rows and rights.can("manage_fields") else [],
    })


def _use_those_of_another(request, event, rights):
    """The rounds and mark sheets of another event, used here too."""
    if not rights.can("manage_fields"):
        raise PermissionDenied
    source = get_object_or_404(events_to_copy_from(event, request.user), pk=request.POST.get("source"))
    rubric.copy_rubric(source, event)
    messages.success(request, f"The rounds and mark sheets are the same as at {source.title} now. You can change them here.")
    return redirect("event_rounds", event.slug)


@never_cache
@login_required
def round_page(request, slug, pk=None):
    """A round and its mark sheet, which nobody changes any more once marks are given (an admin can unlock it)."""
    event = event_for(request.user, slug, "edit_rounds", "judges")
    if event.is_hackathon:
        return redirect("hackathon_manage_round_edit", slug, pk) if pk else redirect("hackathon_manage_round_add", slug)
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
        return redirect("event_rounds", slug)
    return render(request, "judging/round.html", {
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
    return redirect("event_round", round_.event.slug, round_.pk)


DOES = {  # {what the address says: (the right that it needs, what it does, what the next page says)}
    "open": ("edit_rounds", services.open_round_now, "{} is open. The judges can give marks now."),
    "close": ("edit_rounds", services.close_round_now, "{} is closed. The judges can't change their marks any more."),
    "publish": ("publish", services.show_marks, "Every team sees its own marks of {} now."),
    "unpublish": ("publish", services.hide_marks, "The teams don't see their marks of {} any more."),
}


@login_required
@require_POST
def round_do(request, slug, pk, action):
    """Open or close a round, or show or hide its marks, with one press."""
    if action not in DOES:
        raise Http404
    right, do, says = DOES[action]
    round_ = get_object_or_404(_event(request, slug, right).rounds, pk=pk)
    do(round_)
    messages.success(request, says.format(round_.name))
    return redirect("event_rounds", slug)


@login_required
@require_POST
def round_delete(request, slug, pk):
    round_ = get_object_or_404(_event(request, slug, "edit_rounds").rounds, pk=pk)
    if round_.assignments.exists():
        messages.error(request, "The judges have teams in this round. Take those away first.")
        return redirect("event_round", slug, pk)
    round_.delete()
    messages.success(request, f"{round_.name} is deleted.")
    return redirect("event_rounds", slug)


@never_cache
@login_required
def mark_sheets(request, slug):
    """The few things that go for all the mark sheets. The hackathon's page for them (rubric_settings) has every one."""
    event = event_for(request.user, slug, "manage_fields", "judges")
    if event.is_hackathon:
        return redirect("hackathon_rubric_settings", slug)
    form = SheetsForm(request.POST or None, instance=rubric.settings_for(event))
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Saved.")
        return redirect("event_rounds", slug)
    return render(request, "judging/mark_sheets.html", {"event": event, "form": form})


# --- Who marks which team ---------------------------------------------------------------------------


@never_cache
@login_required
def judges(request, slug):
    """The judges, each with their teams in a round, and one button that shares the teams out."""
    event = event_for(request.user, slug, block="judges")
    if event.is_hackathon:
        return redirect("hackathon_manage_allocations", slug)
    rights, all_rounds = Rights(request.user, event), list(event.rounds.all())
    round_, teams = chosen_round(all_rounds, request.GET.get("round")), event.teams.count()
    everyone = list(event.jobs.judges().select_related("person"))
    working = [judge for judge in everyone if judge.is_active]
    form = ShareOutForm(request.POST or None, judges=len(working), rounds=len(all_rounds)) if round_ and working and teams else None
    if request.method == "POST":
        if not rights.can("edit_allocations"):
            raise PermissionDenied
        if form and form.is_valid():
            _share_out(request, all_rounds if form.cleaned_data.get("every_round") else [round_], form.cleaned_data["per_team"])
            return redirect(_judges_in(round_))
    theirs = defaultdict(list)
    for assignment in rubric.sheets_of(round_).select_related("team") if round_ else []:
        theirs[assignment.faculty_id].append(assignment)
    rows = [(judge, sorted(theirs[judge.pk], key=lambda assignment: team_number_order(assignment.team)),
             sum(assignment.is_submitted for assignment in theirs[judge.pk])) for judge in everyone if judge.is_active or judge.pk in theirs]
    return render(request, "judging/judges.html", {
        "event": event, "can": rights, "teams": teams, "judges": working, "rounds": all_rounds, "round": round_, "form": form,
        "rows": rows, "given": any(theirs.values()),
        "alone": sorted(allocation.without_a_judge(round_), key=team_number_order) if form else [],
    })


def _judges_in(round_) -> str:
    return f"{reverse('event_judges', args=[round_.event.slug])}?round={round_.pk}"


def _share_out(request, rounds, per_team) -> None:
    shared = allocation.share_out(rounds, per_team)
    if shared.short:
        names = get_text_list([team.name for team in shared.short], "and")
        messages.warning(request, f"Too few judges may mark {names}: nobody marks a team that they guide or are in.")
    if shared.given:
        messages.success(request, "Done. Every judge has about as many teams.")
    elif not shared.short:
        messages.info(request, "Nothing changed: every team has that many judges already.")


@never_cache
@login_required
def judge(request, slug, pk):
    """Tick the teams that one judge marks in a round, or in all of them."""
    event = event_for(request.user, slug, "edit_allocations", "judges")
    if event.is_hackathon:
        return redirect("hackathon_manage_allocations", slug)
    judge = get_object_or_404(event.jobs.judges().active().select_related("person"), pk=pk)
    all_rounds = list(event.rounds.all())
    round_ = chosen_round(all_rounds, request.GET.get("round"))
    if round_ is None:
        raise Http404
    teams = sorted(rubric.eligible_teams(round_).select_related("room"), key=team_number_order)
    given, others = defaultdict(dict), defaultdict(list)
    for assignment in Assignment.objects.filter(round__event=event).select_related("faculty__person"):
        if assignment.faculty_id == judge.pk:
            given[assignment.round_id][assignment.team_id] = assignment
        elif assignment.round_id == round_.pk:
            others[assignment.team_id].append(assignment.faculty.person.display_name)
    now = given[round_.pk]
    begun = set(round_.assignments.filter(faculty=judge).begun().values_list("team", flat=True))
    marked = {team: assignment for team, assignment in now.items() if team in begun}
    if request.method == "POST":
        ticked = [team for team in teams if str(team.pk) in request.POST.getlist("teams") or team.pk in marked]
        _set_teams(request, judge, all_rounds if request.POST.get("every_round") else [round_], ticked)
        return redirect(_judges_in(round_))
    rules = allocation.Rules(round_)
    return render(request, "judging/judge.html", {
        "event": event, "can": Rights(request.user, event), "judge": judge, "round": round_, "rounds": all_rounds, "back": _judges_in(round_),
        "every_round": all(set(given[other.pk]) in (set(), set(now)) for other in all_rounds),
        "rows": [{"team": team, "ticked": team.pk in now, "marked": marked.get(team.pk), "closed": rules.why_never(judge, team),
                  "others": others[team.pk]} for team in teams],
    })


def _set_teams(request, judge, rounds, teams) -> None:
    for round_ in rounds:
        if stay := allocation.set_teams(judge, round_, teams):
            names = get_text_list([team.name for team in stay], "and")
            messages.warning(request, f"{round_.name}: {names} stayed, because this judge has given them marks there.")
    messages.success(request, f"Saved the teams of {judge.person.display_name}.")


@login_required
@require_POST
def sheet_delete(request, slug, pk):
    """Take one team away from a judge, with the marks that they gave it."""
    event = _event(request, slug, "change_marks")
    must(request.user, "edit_allocations", event)
    sheet = get_object_or_404(Assignment.objects.select_related("round__event", "faculty__person", "team"), pk=pk, round__event=event)
    allocation.take_away(Assignment.objects.filter(pk=pk), with_marks=True)
    messages.success(request, f"{sheet.faculty.person.display_name} doesn't mark {sheet.team.name} any more.")
    return redirect(_judges_in(sheet.round))


@login_required
@require_POST
def judges_clear(request, slug):
    """Take all the teams away from all the judges. What someone has begun with stays."""
    event = _event(request, slug, "edit_allocations")
    gone, kept = allocation.take_away(Assignment.objects.filter(round__event=event))
    messages.success(request, "The judges have no teams any more." if not kept else
                     f"Done. The {kept} mark sheet{'s' if kept != 1 else ''} that a judge has begun with stayed.")
    return redirect("event_judges", slug)


# --- The marks, and who goes on ---------------------------------------------------------------------


@never_cache
@login_required
def marks(request, slug):
    """The teams of a round, the best first, each with the mark sheets of its judges. Where all rounds count, there is also a
    page with all of them together, and it comes first."""
    event = event_for(request.user, slug, "see_marks", "judges")
    if event.is_hackathon:
        return redirect("hackathon_marks", slug)
    all_rounds, count = list(event.rounds.all()), deciding_rounds(event)
    asked = next((round_ for round_ in all_rounds if str(round_.pk) == request.GET.get("round")), None)
    shown = {"event": event, "can": Rights(request.user, event), "rounds": all_rounds, "all_count": len(count) > 1}
    if asked is None and len(count) > 1:
        shares = {round_: round(rubric.shares(all_rounds)[round_.pk] * 100) for round_ in all_rounds}
        rows = [(row, [(round_, row.percents.get(round_.pk)) for round_ in all_rounds]) for row in ranking(event)]
        return render(request, "judging/marks_together.html", {
            **shown, "rows": rows, "missing": missing_sheets(all_rounds), "shares": shares if len(set(shares.values())) > 1 else {}})
    round_ = asked or (count or all_rounds or [None])[0]
    rows = standings(round_) if round_ else []
    return render(request, "judging/marks.html", {
        **shown, "round": round_, "rows": rows, "missing": sum(len(row.missing) for row in rows),
        "decided": bool(round_) and round_.outcomes.exists(),
        "next_round": rubric.next_round(round_) if round_ and count and rubric.eliminating(event) else None,
    })


@never_cache
@login_required
def change_marks(request, slug, pk):
    """Change the marks that a judge gave a team, or let the judge change them again. Either way the reason is kept."""
    event = event_for(request.user, slug, block="judges")
    assignment = get_object_or_404(
        Assignment.objects.select_related("round", "faculty__person", "team__room"), pk=pk, round__event=event)
    rights = Rights(request.user, event)
    can_change, can_reopen = rights.can("change_marks"), rights.can("reopen_marks")
    if not (can_change or can_reopen):
        raise PermissionDenied
    form = ChangeMarksForm(request.POST or None, criteria=assignment.round.criteria.all(),
                           scores={score.criterion_id: score for score in assignment.scores.all()}, assignment=assignment)
    if request.method == "POST":
        reopening = request.POST.get("action") == "reopen"
        must(request.user, "reopen_marks" if reopening else "change_marks", event)
        if form.is_valid():
            reason = form.cleaned_data["reason"]
            try:
                if reopening:
                    services.reopen_marks(assignment, request.user, reason)
                    messages.success(request, f"Reopened: {assignment.faculty} can change these marks again while the round is open.")
                else:
                    services.change_marks(assignment, request.user, form.ratings(), reason, form.cleaned_data["remarks"])
                    messages.success(request, "Marks changed. The reason is recorded and appears in the marks Excel.")
                return redirect("event_marks", slug)
            except ValidationError as why:
                form.add_error(None, why)
    return render(request, "judging/change_marks.html", {
        "event": event, "assignment": assignment, "form": form, "can_change": can_change, "can_reopen": can_reopen,
        "history": assignment.changes.select_related("changed_by"),
    })


@never_cache
@login_required
def who_goes_on(request, slug, pk):
    """Tick the teams of a round that go on to the next one. The teams see it on their own page as soon as it is saved."""
    event = event_for(request.user, slug, block="rounds")
    if event.is_hackathon:
        return redirect("hackathon_advance", slug, pk)
    if not Rights(request.user, event).is_admin:
        raise PermissionDenied
    round_ = get_object_or_404(event.rounds, pk=pk)
    rows, following = standings(round_), rubric.next_round(round_)
    if following is None or not rubric.eliminating(event):
        raise Http404
    decided = dict(round_.outcomes.values_list("team", "advanced"))
    if request.method == "POST":
        teams = [row.team for row in rows if str(row.team.pk) in request.POST.getlist("advance")]
        if teams:
            rubric.decide(round_, [row.team for row in rows], teams, by=request.user)
            messages.success(request, f"{len(teams)} of {len(rows)} teams go on to {following.name}. The teams see it on their own page.")
            return redirect("event_rounds", slug)
        messages.error(request, "Tick the teams that go on first.")
    has_rule = round_.min_total is not None or round_.key_criterion_id
    for row in rows:
        fits, row.why = rubric.meets_rule(round_, row.score)
        row.ticked = decided.get(row.team.pk, bool(has_rule and fits))
    return render(request, "judging/who_goes_on.html", {
        "event": event, "round": round_, "next_round": following, "rows": rows, "decided": decided,
        "missing": sum(len(row.missing) for row in rows), "ticked": sum(row.ticked for row in rows),
    })
