"""What a judge sees: their teams, one round at a time, and the mark sheet of each one. The same at every kind of event."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateformat import format as written_as
from django.views.decorators.cache import never_cache

from attendance.selectors import who_is_here
from times.selectors import by_time, times_of

from . import rubric
from .forms import MarksForm
from .models import Assignment
from .rubric_file import band_rows
from .selectors import JudgedRound, round_to_mark, rounds_to_judge
from .services import MarkingClosed, save_ratings


@never_cache
@login_required
def your_teams(request, slug):
    """Who a judge marks next, and how far they are. With more than one round, ?round= says which one."""
    job = get_object_or_404(request.user.jobs.judges().active().select_related("event"), event__slug=slug)
    rounds = rounds_to_judge(job, "team__members__registration__person", "scores")
    judged = next((each for each in rounds if str(each.round.pk) == request.GET.get("round")), None) or round_to_mark(rounds)
    return render(request, "judging/your_teams.html", {
        "event": job.event, "rounds": [each.round for each in rounds], "judged": judged, **(_in_order(job.event, judged) if judged else {}),
    })


def _in_order(event, judged: JudgedRound) -> dict:
    """The teams of a round as their judge gets to them, each with .where it is and who of it is .here (None: nobody can tell)."""
    sheets = by_time(event, judged.round, judged.assignments)
    here = who_is_here(event, [sheet.team for sheet in sheets])
    for sheet in sheets:
        sheet.here = here.get(sheet.team_id)
        sheet.where = sheet.time.where if sheet.time else str(sheet.team.room or "")
    left, places = [sheet for sheet in sheets if not sheet.is_submitted], {sheet.where for sheet in sheets}
    days = {timezone.localdate(sheet.time.starts_at) for sheet in sheets if sheet.time}
    return {
        "round": judged.round, "sheets": sheets, "left": left, "has_times": bool(days), "several_days": len(days) > 1,
        "several_places": len(places) > 1, "place": places.pop() if len(places) == 1 else "",
        # A team of which nobody is here waits until the others are marked.
        "next": min(left, key=lambda sheet: sheet.here == set()) if left and judged.round.is_open() else None,
    }


@never_cache
@login_required
def mark_sheet(request, pk):
    """The stars that a judge gives one team. The page sends them along by itself after every change (static/js/marks.js), and
    the judge hands the sheet in with a button."""
    # Only the judge's own sheet: anyone else's is a 404.
    sheet = get_object_or_404(
        Assignment.objects.select_related("round__event", "team__room", "team__mentor", "team__problem", "faculty"),
        pk=pk, faculty__person=request.user, faculty__is_active=True,
    )
    round_, team = sheet.round, sheet.team
    ids = rubric.eligible_team_ids(round_)
    if ids is not None and team.pk not in ids:
        raise Http404("This team did not go on to this round.")
    event, form = round_.event, _form_of(sheet, request.POST if request.method == "POST" else None)
    if request.method == "POST" and not request.accepts("text/html"):
        return _save_by_itself(sheet, form)
    if request.method == "POST" and form.is_valid():
        submitting = "submit" in request.POST
        if not submitting or form.require_all():
            try:
                _save(sheet, form, submitting)
            except (MarkingClosed, ValidationError) as exc:
                messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))
                return redirect("judge_sheet", sheet.pk)
            if submitting:
                messages.success(request, f"Marks for {team.name} submitted.")
                return redirect("judge_teams", event.slug)
            messages.success(request, "Saved. You can change these until you submit or the round closes.")
            return redirect("judge_sheet", sheet.pk)
    with_bands = rubric.names_bands(event)
    return render(request, "judging/mark_sheet.html", {
        "sheet": sheet, "event": event, "round": round_, "team": team, "form": form,
        "time": times_of(team).get(round_), "here": who_is_here(event, [team]).get(team.pk),
        "people": [member.registration for member in team.members.select_related("registration__person")],
        "editable": round_.is_open() and not sheet.is_submitted,
        "guidance": rubric.settings_for(event).guidance,
        "bands": rubric.bands(event) if with_bands else [],
        "band_rows": band_rows(event) if with_bands else [],
    })


def _form_of(sheet, data) -> MarksForm:
    """The lines of the round to give stars for, and whatever else this event asks its judges."""
    round_, settings = sheet.round, rubric.settings_for(sheet.round.event)
    is_last = not round_.event.rounds.filter(position__gt=round_.position).exists()
    extras = {
        "prompts": rubric.prompts(round_), "red_flags": settings.red_flags, "self_score_max": settings.self_score_max,
        "recommendations": settings.recommendations if is_last else [], "allow_override": round_.allow_override,
    }
    given = {score.criterion_id: score for score in sheet.scores.all()}
    return MarksForm(data, criteria=round_.criteria.all(), scores=given, assignment=sheet, extras=extras)


def _save(sheet, form, submit: bool) -> Assignment:
    return save_ratings(sheet, form.ratings(), form.cleaned_data["remarks"], submit, form.extra_values())


def _save_by_itself(sheet, form) -> JsonResponse:
    """What the page hears when it sent the marks along: when they were saved, or why they weren't."""
    if not form.is_valid():
        name, wrong = next(iter(form.errors.items()))
        return JsonResponse({"why": f"{form.fields[name].label}: {wrong[0]}"}, status=422)
    try:
        return JsonResponse({"saved_at": written_as(_save(sheet, form, submit=False).updated_at, "Uu")})
    except MarkingClosed as why:
        sheet.refresh_from_db(fields=["submitted_at"])
        return JsonResponse({"why": str(why), "is_submitted": sheet.is_submitted}, status=409)
