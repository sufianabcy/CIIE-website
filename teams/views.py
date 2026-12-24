"""What somebody who takes part does with their own team: who is in it, the problem it picks and the idea it sends in.

A hackathon has a page of its own for the team, My hackathon (hackathon/views.py). Picking and sending in are the same there.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from hackathon.selectors import rounds_for_students
from registrations.answers import unanswered
from registrations.selectors import signup_state, why_they_stay
from times.selectors import next_time, times_of

from . import ideas, services
from .forms import IdeaForm, NewTeamForm, TeammateForm
from .selectors import locked_reason, membership_of, own_place, problems_of, size_limits, work_of
from .services import TeamError
from .signup import bring_teammate, create_team


def _own_place(request, slug):
    place = own_place(request.user, slug)
    if place.event.is_hackathon:
        raise Http404
    return place


def _team_page(request, place, *, start=None, mate=None):
    """Someone's own team, or the boxes to start one. start and mate: what was typed for a new team, or for one more teammate,
    with what is wrong with it."""
    event, member = place.event, membership_of(place)
    team, locked = member.team if member else None, locked_reason(event)
    people = list(team.members.select_related("registration__person").order_by("-is_leader", "pk")) if team else []
    low, high = size_limits(event)
    leads = bool(member and member.is_leader and not locked)
    questions, times = list(event.questions_asked()), times_of(team) if team else {}
    return render(request, "teams/own_team.html", {
        "event": event, "place": place, "team": team, "people": people, "too_few": max(low - len(people), 0), "locked": locked, "leads": leads,
        "may_add": signup_state(event)[0],
        "start": None if team or locked else start or NewTeamForm(event=event),
        "mate": mate or TeammateForm(prefix="mate", event=event) if leads and len(people) < high else None,
        "work": work_of(event), "next_time": next_time(times), "rounds": rounds_for_students(event, team, times),
        "questions": questions, "unanswered": unanswered(place, questions),
        "can_cancel": not why_they_stay(place),
    })


@never_cache
@login_required
def own_team(request, slug):
    return _team_page(request, _own_place(request, slug))


@never_cache
@login_required
@require_POST
def start_own_team(request, slug):
    """Someone without a team starts one and leads it. While people can sign up, teammates who have no place yet get one too."""
    place = _own_place(request, slug)
    form = NewTeamForm(request.POST, event=place.event)
    if form.is_valid():
        try:
            team = create_team(place, form.cleaned_data["name"], form.teammates, may_add=signup_state(place.event)[0])
        except TeamError as exc:
            form.show(exc)
        else:
            messages.success(request, f"{team.name} is ready, and you lead it.")
            return redirect("own_team", slug)
    return _team_page(request, place, start=form)


@never_cache
@login_required
@require_POST
def add_own_teammate(request, slug):
    """The leader of a team brings one more person into it."""
    place = _own_place(request, slug)
    form = TeammateForm(request.POST, prefix="mate", event=place.event)
    if form.is_valid():
        try:
            added = bring_teammate(place, form.teammate, may_add=signup_state(place.event)[0])
        except TeamError as exc:
            form.show(exc.lines.get(0, exc))
        else:
            messages.success(request, f"{added.person.display_name} is in your team now.")
            return redirect("own_team", slug)
    return _team_page(request, place, mate=form)


@login_required
@require_POST
def change_own_team(request, slug):
    """What takes one tap or one word. The leader can take someone out, hand over the lead, or name a team that only has a
    number; and everybody can leave."""
    place, action, chosen = _own_place(request, slug), request.POST.get("action"), request.POST.get("member")
    try:
        if action == "remove":
            done = f"{services.remove_teammate(place, chosen).person.display_name} is not in your team any more."
        elif action == "lead":
            done = f"{services.hand_over(place, chosen).person.display_name} leads your team now."
        elif action == "rename":
            done = f"Your team is called {services.name_team(place, request.POST.get('name', '')).name} now."
        elif action == "leave":
            done = f"You left {services.leave_own_team(place).name}. You still have your place."
        else:
            raise Http404
    except TeamError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, done)
    return redirect("own_team", slug)


# --- What the team works on ---------------------------------------------------------------------


def _with_a_team(request, slug, block):
    """(their place at an event with this block, their team), or None and a word about it when they are in no team."""
    place = own_place(request.user, slug)
    if not place.event.has(block):
        raise Http404
    member = membership_of(place)
    if member is None:
        messages.info(request, "You need a team first.")
    return place, member.team if member else None


@never_cache
@login_required
def own_problem(request, slug):
    """The list of problems, for somebody who picks one for their team."""
    place, team = _with_a_team(request, slug, "problems")
    work = work_of(place.event)
    if team is None or not work.can_pick:
        return redirect(place.get_home_url())
    if request.method == "POST":
        problem = get_object_or_404(place.event.problems, pk=request.POST.get("problem"))
        try:
            ideas.pick(place, problem)
        except TeamError as exc:
            messages.error(request, str(exc))
            return redirect("own_problem", slug)
        messages.success(request, f"Your problem is “{problem.title}”.")
        return redirect(place.get_home_url())
    return render(request, "teams/own_problem.html", {
        "event": place.event, "place": place, "team": team, "work": work, "problems": problems_of(place.event)})


@never_cache
@login_required
def own_idea(request, slug):
    """Somebody writes down what their team wants to do, or changes it."""
    place, team = _with_a_team(request, slug, "ideas")
    work = work_of(place.event)
    if team is None or not work.can_send:
        return redirect(place.get_home_url())
    form = IdeaForm(request.POST or None, instance=team)
    if request.method == "POST" and form.is_valid():
        try:
            ideas.send_idea(place, **form.idea)
        except TeamError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, f"Saved. Everyone in {team.name} can change it until the last moment.")
            return redirect(place.get_home_url())
    return render(request, "teams/own_idea.html", {
        "form": form, "team": team, "until": work.until, "heading": "Your project" if place.event.is_hackathon else "Your idea",
        "title": place.event.title, "button": "Save" if team.idea_at else "Send it in", "back_url": place.get_home_url(), "back_name": team.name,
    })
