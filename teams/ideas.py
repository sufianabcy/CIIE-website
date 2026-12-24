"""What the teams of an event work on: the problems that the organisers put on a list, the one that each team picks, and the idea
that it sends in. Every change to them comes here, whether an organiser makes it or somebody in a team.

Everybody in a team may pick for it and send in its idea, not only its leader: until the last moment (selectors.last_moment)
they can change both as often as they like. The organisers can always change them.
"""

from django.db import transaction
from django.utils import timezone

from events.ordering import last, move, number

from .models import Problem, Team
from .selectors import ideas_closed, membership_of, problems_are_out
from .services import TeamError


# --- The list of problems -----------------------------------------------------------------------


@transaction.atomic
def save_problem(problem) -> Problem:
    """A new one goes to the end of the list."""
    if not problem.pk:
        problem.position = last(problem.event.problems.all()) + 1
    problem.save()
    return problem


@transaction.atomic
def add_problems(event, problems) -> int:
    """Put several at the end of the list, each a (title, more words). One that is on it already is left out. Returns how many
    are new."""
    here, new = {problem.title.lower() for problem in event.problems.all()}, 0
    for title, details in problems:
        if title.lower() not in here:
            here.add(title.lower())
            save_problem(Problem(event=event, title=title, details=details))
            new += 1
    return new


@transaction.atomic
def move_problem(problem, *, up: bool) -> None:
    move(problem, problem.event.problems.all(), up=up)


@transaction.atomic
def delete_problem(problem) -> None:
    """The teams that picked it have none then, and can pick another one."""
    problem.delete()
    number(problem.event.problems.all())


# --- What a team does ---------------------------------------------------------------------------


def _own_team(place) -> Team:
    """The team of someone who takes part, while it can still change what it works on."""
    if closed := ideas_closed(place.event):
        raise TeamError(closed)
    member = membership_of(place)
    if member is None:
        raise TeamError("You're not in a team yet.")
    return member.team


@transaction.atomic
def pick(place, problem) -> Team:
    """Somebody picks this problem for their team, instead of the one it had."""
    team = _own_team(place)
    if not problems_are_out(place.event):
        raise TeamError("The problems aren't out yet.")
    problem = Problem.objects.select_for_update().get(pk=problem.pk)  # one team after another, so that no more get it than can
    if team.problem_id == problem.pk:
        return team
    if problem.most_teams is not None and problem.teams.count() >= problem.most_teams:
        raise TeamError(f"Another team was faster: “{problem.title}” is full now. Pick another one.")
    team.problem = problem
    team.save(update_fields=["problem"])
    return team


@transaction.atomic
def send_idea(place, *, title, words, link) -> Team:
    """Somebody sends in the idea of their team, or changes it."""
    return _change_idea(_own_team(place), place.person, title=title, words=words, link=link)


@transaction.atomic
def change_work(team, by, *, problem, category, **idea) -> Team:
    """An organiser writes down what a team works on. Its problem may be one that is full."""
    if (team.problem, team.category) != (problem, category):
        team.problem, team.category = problem, category
        team.save(update_fields=["problem", "category"])
    return _change_idea(team, by, **idea)


def _change_idea(team, by, *, title, words, link) -> Team:
    """Save what a team wants to do, and who said so when."""
    idea = {"project_title": title, "project_description": words, "link": link}
    if any(getattr(team, name) != value for name, value in idea.items()):
        for name, value in {**idea, "idea_by": by, "idea_at": timezone.now()}.items():
            setattr(team, name, value)
        team.save(update_fields=[*idea, "idea_by", "idea_at"])
    return team
