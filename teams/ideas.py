"""What the teams of an event work on: the problems that the organisers put on a list, the one that each team picks, and the idea
that it sends in. Every change to them comes here, whether an organiser makes it, somebody in a team, or an Excel sheet.

Everybody in a team may pick for it and send in its idea, not only its leader: until the last moment (selectors.last_moment)
they can change both as often as they like. The organisers can always change them.
"""

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from events.ordering import last, move, number

from .models import Problem, Team, shorter
from .selectors import find_problem, ideas_closed, membership_of, problems_are_out
from .services import TeamError

LONGEST = {name: Team._meta.get_field(name).max_length for name in ("project_title", "category", "link")}
SHOWN = 60  # as much of a cell as a message repeats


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


# --- From an Excel sheet ------------------------------------------------------------------------


@transaction.atomic
def fill_in_work(team, by, *, problem=None, category="", title="", words="", link="") -> Team:
    """What a sheet says about the work of a team (read_work). What is empty there stays as it is."""
    return change_work(team, by, problem=problem or team.problem, category=category or team.category, title=title or team.project_title,
                       words=words or team.project_description, link=link or team.link)


def read_work(problems, row) -> tuple[dict, list[str]]:
    """(what a row says about the work of its team, as fill_in_work takes it, [what is left out of it, and why]).

    problems: the list of the event. row: {the name of a column: what is in it}, not always with all of them.
    """
    title, category, picked, link = (" ".join(str(row.get(name) or "").split()) for name in ("project_title", "category", "problem", "link"))
    work = {
        "problem": find_problem(problems, picked), "link": _address(link), "words": str(row.get("project_description") or "").strip(),
        "title": shorter(title, LONGEST["project_title"]), "category": shorter(category, LONGEST["category"]),
    }
    if work["title"] != title:
        work["words"] = work["words"] or title  # the whole of it, where there is room for it
    left_out = {
        f"\"{shorter(picked, SHOWN)}\" is left out, because it isn't on the list of problems.": picked and not work["problem"],
        f"\"{shorter(link, SHOWN)}\" is left out, because it isn't a web address.": link and not work["link"],
        f"the end of \"{shorter(title, SHOWN)}\" is left out: a title has {LONGEST['project_title']} characters at most.":
            title not in (work["title"], work["words"]),
        f"the end of \"{shorter(category, SHOWN)}\" is left out: a category has {LONGEST['category']} characters at most.": category != work["category"],
    }
    return work, [why for why, is_so in left_out.items() if is_so]


def _address(text) -> str:
    """The address of a page, or "" where the text is none: "slides.pptx" is only the name of a file."""
    try:
        return forms.URLField(max_length=LONGEST["link"], assume_scheme="https").clean(text) if "/" in text else ""
    except ValidationError:
        return ""
