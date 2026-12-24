"""What a judge sees: the teams that they mark, round by round, and the mark sheet of each one. The same at every kind of event."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache

from times.selectors import by_time, times_of

from . import rubric
from .forms import MarksForm
from .models import Assignment, Round
from .rubric_file import band_rows
from .selectors import rounds_to_judge
from .services import MarkingClosed, save_ratings


@never_cache
@login_required
def your_teams(request, slug):
    role = get_object_or_404(request.user.jobs.judges().active().select_related("event"), event__slug=slug)
    rounds = rounds_to_judge(role, "team__members__registration__person", "scores")
    for judged in rounds:
        judged.assignments = by_time(role.event, judged.round, judged.assignments)
    return render(request, "judging/your_teams.html", {"role": role, "event": role.event, "rounds": rounds})


@never_cache
@login_required
def mark_sheet(request, pk):
    # Only the judge's own sheet: anyone else's is a 404.
    assignment = get_object_or_404(
        Assignment.objects.select_related("round__event", "team__room", "team__mentor", "faculty"),
        pk=pk, faculty__person=request.user, faculty__is_active=True,
    )
    round_ = assignment.round
    ids = rubric.eligible_team_ids(round_)
    if ids is not None and assignment.team_id not in ids:
        raise Http404("This team did not advance to this round.")
    criteria = round_.criteria.all()
    given = {s.criterion_id: s for s in assignment.scores.all()}
    scores = {pk: s.marks for pk, s in given.items()}
    settings_row = rubric.settings_for(round_.event)
    final = not Round.objects.filter(event=round_.event, position__gt=round_.position).exists()
    extras = {
        "prompts": rubric.prompts(round_), "red_flags": settings_row.red_flags, "self_score_max": settings_row.self_score_max,
        "recommendations": settings_row.recommendations if final else [], "allow_override": round_.allow_override,
    }
    form = MarksForm(request.POST or None, criteria=criteria, scores=given, assignment=assignment, extras=extras)
    is_open = round_.is_open()
    if request.method == "POST" and form.is_valid():
        submitting = "submit" in request.POST
        if not submitting or form.require_all():
            try:
                save_ratings(assignment, form.ratings(), form.cleaned_data["remarks"], submitting, form.extra_values())
            except (MarkingClosed, ValidationError) as exc:
                messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))
                return redirect("judge_sheet", assignment.pk)
            if submitting:
                messages.success(request, f"Marks for {assignment.team.name} submitted.")
                return redirect("judge_teams", round_.event.slug)
            messages.success(request, "Saved. You can change these until you submit or the round closes.")
            return redirect("judge_sheet", assignment.pk)
    members = [m.registration.person for m in assignment.team.members.select_related("registration__person")]
    with_bands = rubric.names_bands(round_.event)
    return render(
        request, "judging/mark_sheet.html",
        {
            "assignment": assignment, "event": round_.event, "round": round_, "team": assignment.team,
            "times": {each: time for each, time in times_of(assignment.team).items() if each == round_},
            "members": members, "form": form, "is_open": is_open, "out_of": round_.out_of,
            "total": sum(scores.values()) if scores else None,
            "editable": is_open and not assignment.is_submitted,
            "guidance": settings_row.guidance,
            "bands": rubric.bands(round_.event) if with_bands else [],
            "band_rows": band_rows(round_.event) if with_bands else [],
            "saved_bands": {c.pk: rubric.band_for(round_.event, scores.get(c.pk), c.max_marks) for c in criteria} if with_bands else {},
        },
    )
