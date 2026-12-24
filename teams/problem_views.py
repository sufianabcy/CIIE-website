"""The pages where organisers make the list of problems for the teams, say until when these can pick one and send in their idea,
and read the ideas."""

from copy import copy

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.rules import Rights, is_admin
from access.selectors import event_for
from people.navigation import next_page

from . import ideas
from .forms import ProblemForm, ProblemsForm, TeamRulesForm
from .models import Problem
from .selectors import ideas_of, last_moment, problems_are_out, problems_of, rules_of
from .services import set_rules


@never_cache
@login_required
def rules(request, slug):
    """How teams work at an event: how big they are, who makes them, and when they pick a problem and send in their idea."""
    event = event_for(request.user, slug, "edit_teams", "teams")
    # At a hackathon only an admin locks the teams.
    form = TeamRulesForm(request.POST or None, instance=copy(rules_of(event)), may_lock=is_admin(request.user) or not event.is_hackathon)
    back = next_page(request) or reverse("event_teams", args=[slug])
    if request.method == "POST" and form.is_valid():
        set_rules(event, **form.cleaned_data)
        messages.success(request, "Saved.")
        return redirect(back)
    return render(request, "layouts/boxes.html", {"form": form, "heading": "How teams work here", "title": event.title, "back_url": back})


# --- The list of problems -----------------------------------------------------------------------


@never_cache
@login_required
def problems(request, slug):
    """The problems, with the teams that picked each one. Whoever looks after the teams can change them."""
    if request.method == "POST":
        event = event_for(request.user, slug, "edit_teams", "problems")
        ideas.move_problem(get_object_or_404(event.problems, pk=request.POST.get("problem")), up=request.POST.get("move") == "up")
        return redirect("event_problems", slug)
    event = event_for(request.user, slug, block="problems")
    rows = problems_of(event)
    return render(request, "teams/problems.html", {
        "event": event, "can": Rights(request.user, event), "problems": rows, "picked": sum(row.picked for row in rows),
        "teams": event.teams.count(), "are_out": problems_are_out(event), "rules": rules_of(event), "until": last_moment(event),
    })


@never_cache
@login_required
def problem(request, slug, pk=None):
    """Change a problem, or add one."""
    event = event_for(request.user, slug, "edit_teams", "problems")
    row = get_object_or_404(event.problems, pk=pk) if pk else Problem(event=event)
    form = ProblemForm(request.POST or None, instance=row)
    if request.method == "POST" and form.is_valid():
        ideas.save_problem(form.save(commit=False))
        messages.success(request, "Saved.")
        return redirect("event_problems", slug)
    return render(request, "teams/problem.html", {
        "form": form, "problem": row, "picked": row.teams.count() if pk else 0, "heading": "Change a problem" if pk else "Add a problem",
        "title": event.title, "back_url": reverse("event_problems", args=[slug]), "back_name": "Problems",
    })


@never_cache
@login_required
def problems_add(request, slug):
    """A whole list of problems at once, typed or copied from somewhere."""
    event = event_for(request.user, slug, "edit_teams", "problems")
    form = ProblemsForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        given = form.cleaned_data["lines"]
        new = ideas.add_problems(event, given)
        if new:
            messages.success(request, f"{new} problem{' is' if new == 1 else 's are'} on the list now.")
        if new < len(given):
            messages.info(request, f"{len(given) - new} {'was' if len(given) - new == 1 else 'were'} on it already.")
        return redirect("event_problems", slug)
    return render(request, "layouts/boxes.html", {
        "form": form, "heading": "Add several problems", "title": event.title, "button": "Add them",
        "lead": "They go to the end of the list. What is on it already stays as it is.",
        "back_url": reverse("event_problems", args=[slug]), "back_name": "Problems",
    })


@login_required
@require_POST
def problem_delete(request, slug, pk):
    event = event_for(request.user, slug, "edit_teams", "problems")
    ideas.delete_problem(get_object_or_404(event.problems, pk=pk))
    messages.success(request, "The problem is deleted.")
    return redirect("event_problems", slug)


# --- The ideas ------------------------------------------------------------------------------------


@never_cache
@login_required
def event_ideas(request, slug):
    """What every team has sent in, and who still has to."""
    event = event_for(request.user, slug, block="ideas")
    sent, missing = ideas_of(event)
    return render(request, "teams/ideas.html", {
        "event": event, "can": Rights(request.user, event), "sent": sent, "missing": missing, "teams": len(sent) + len(missing),
        "until": last_moment(event), "rules": rules_of(event),
    })
