"""What teams work on: the organisers make a list of problems, each team picks one, and sends in its idea before the last moment."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from access.services import change_job, give_job
from registrations.models import Registration
from registrations.services import add_person
from teams import ideas
from teams.forms import ProblemsForm
from teams.models import Problem, Team
from teams.selectors import problems_of, rules_of
from teams.services import TeamError, join, new_team, set_rules


@pytest.fixture
def ideathon(make_event, organiser):
    event = make_event(kind="ideathon", title="Idea Sprint", kl_only=False, teams=(1, 3))
    give_job(event, organiser, "organiser")
    return event


@pytest.fixture
def team_of(make_person):
    """A new team of somebody with this name, and their place."""

    def make(event, person_name, team_name):
        place = add_person(event, make_person(full_name=person_name), source=Registration.Source.IMPORT, by=None).registration
        team = new_team(event, team_name)
        join(place, team)
        return team, place

    return make


@pytest.fixture
def page_of(client):
    """A page as this person sees it, or what it says after they sent something."""

    def look(person, name, *args, send=None, query=""):
        client.force_login(person)
        url = reverse(name, args=args) + query
        response = client.get(url, follow=True) if send is None else client.post(url, send, follow=True)
        return response.content.decode() if response.status_code == 200 else response.status_code

    return look


def titles(event):
    return [f"{problem.position} {problem.title}" for problem in event.problems.all()]


# --- The list of problems -----------------------------------------------------------------------


@pytest.mark.parametrize(("typed", "problems"), [
    ("Waste bins\n\n  Traffic   at the gate  \n", [("Waste bins", ""), ("Traffic at the gate", "")]),
    ("1. Waste bins\n2) Traffic\n- Water\n• Light", [("Waste bins", ""), ("Traffic", ""), ("Water", ""), ("Light", "")]),
    ("3D printing for all\n24 hour library", [("3D printing for all", ""), ("24 hour library", "")]),
    ("1\tWaste bins\tThey are full by noon\n2\tTraffic\t", [("Waste bins", "They are full by noon"), ("Traffic", "")]),
    ('Waste bins\t"Full by noon.\nNobody empties them."\nTraffic\tAt 9', [("Waste bins", "Full by noon.\nNobody empties them."), ("Traffic", "At 9")]),
])
def test_a_list_is_typed_or_copied(typed, problems):
    form = ProblemsForm({"lines": typed})
    assert form.is_valid() and form.cleaned_data["lines"] == problems


def test_a_long_problem_gets_a_shorter_title():
    long = "How can we " + "help everyone " * 20
    form = ProblemsForm({"lines": f"{long}\tMore words"})
    assert form.is_valid()
    [(title, details)] = form.cleaned_data["lines"]
    assert len(title) <= 200 and title.endswith("help…") and details == f"{long.strip()}\nMore words"


def test_organisers_make_the_list(ideathon, organiser, team_of, page_of):
    slug = ideathon.slug
    assert "No problems yet" in page_of(organiser, "event_problems", slug)
    page = page_of(organiser, "event_problems_add", slug, send={"lines": "Waste bins\nTraffic\nWater"})
    assert "3 problems are on the list now." in page and "No team yet" in page
    page = page_of(organiser, "event_problems_add", slug, send={"lines": "traffic\nLight"})
    assert "1 problem is on the list now." in page and "1 was on it already." in page
    page_of(organiser, "event_problem_add", slug, send={"title": "Food", "details": "In the canteen", "most_teams": "2"})
    assert titles(ideathon) == ["1 Waste bins", "2 Traffic", "3 Water", "4 Light", "5 Food"]
    food = ideathon.problems.get(title="Food")
    assert "At least 1, or leave it empty." in page_of(organiser, "event_problem", slug, food.pk, send={"title": "Food", "most_teams": "0"})
    page_of(organiser, "event_problems", slug, send={"problem": food.pk, "move": "up"})
    page_of(organiser, "event_problems", slug, send={"problem": ideathon.problems.get(title="Waste bins").pk, "move": "down"})
    assert titles(ideathon) == ["1 Traffic", "2 Waste bins", "3 Water", "4 Food", "5 Light"]

    team, place = team_of(ideathon, "Asha Rao", "Rockets")
    ideas.pick(place, food)
    page = page_of(organiser, "event_problems", slug)
    assert "1 team: Rockets · 1 more can pick it" in page and "1 of 1 teams have picked one" in page
    assert "1 team has picked it, and need" not in page and "1 team has picked this one." in page_of(organiser, "event_problem", slug, food.pk)
    page_of(organiser, "event_problem_delete", slug, food.pk, send={})
    team.refresh_from_db()
    assert team.problem is None and titles(ideathon) == ["1 Traffic", "2 Waste bins", "3 Water", "4 Light"]


def test_who_may_change_the_list(ideathon, organiser, make_event, make_person, page_of):
    [problem] = [ideas.save_problem(Problem(event=ideathon, title="Waste bins"))]
    helper, slug = make_person(), ideathon.slug
    give_job(ideathon, helper, "volunteer")
    assert page_of(helper, "event_problems", slug) == page_of(helper, "event_ideas", slug) == 403
    change_job(ideathon.jobs.get(person=organiser), switches={"edit_teams": False})
    page = page_of(organiser, "event_problems", slug)
    assert "Waste bins" in page and "Add a problem" not in page and "Change" not in page
    for name, *args in (("event_problems",), ("event_problem_add",), ("event_problems_add",), ("event_problem", problem.pk), ("event_problem_delete", problem.pk)):
        assert page_of(organiser, name, slug, *args, send={"problem": problem.pk, "move": "up"}) == 403
    assert page_of(organiser, "team_rules", slug) == 403
    session = make_event(kind="session")
    give_job(session, organiser, "organiser")
    assert page_of(organiser, "event_problems", session.slug) == page_of(organiser, "event_ideas", session.slug) == 404


# --- A team picks one ----------------------------------------------------------------------------


def test_a_team_picks_a_problem(ideathon, team_of, page_of, make_person, make_event):
    team, asha = team_of(ideathon, "Asha Rao", "Rockets")
    ravi = add_person(ideathon, make_person(full_name="Ravi Kumar"), source=Registration.Source.IMPORT, by=None).registration
    join(ravi, team)
    ideas.add_problems(ideathon, [("Waste bins", "They are full by noon."), ("Traffic", "")])
    waste, traffic = ideathon.problems.all()
    slug = ideathon.slug
    assert "Pick a problem" in page_of(asha.person, "own_team", slug)
    page = page_of(ravi.person, "own_problem", slug)  # not only the leader
    assert "1. Waste bins" in page and "They are full by noon." in page
    page = page_of(ravi.person, "own_problem", slug, send={"problem": waste.pk})
    assert "Your problem is “Waste bins”." in page and "Pick another problem" in page and 'data-testid="pick-a-problem"' not in page
    assert "This is yours now." in page_of(asha.person, "own_problem", slug)
    page_of(asha.person, "own_problem", slug, send={"problem": traffic.pk})
    team.refresh_from_db()
    assert team.problem == traffic

    elsewhere = ideas.save_problem(Problem(event=make_event(kind="ideathon"), title="Elsewhere"))
    assert page_of(asha.person, "own_problem", slug, send={"problem": elsewhere.pk}) == 404
    alone = add_person(ideathon, make_person(), source=Registration.Source.IMPORT, by=None).registration
    assert "You need a team first." in page_of(alone.person, "own_problem", slug)
    assert page_of(make_person(), "own_problem", slug) == 404


def test_only_so_many_teams_get_a_problem(ideathon, team_of, page_of):
    waste = ideas.save_problem(Problem(event=ideathon, title="Waste bins", most_teams=1))
    _, asha = team_of(ideathon, "Asha Rao", "Rockets")
    _, ravi = team_of(ideathon, "Ravi Kumar", "Comets")
    assert "1 more team can pick it." in page_of(ravi.person, "own_problem", ideathon.slug)
    ideas.pick(asha, waste)
    ideas.pick(asha, waste)  # again: they have it already
    page = page_of(ravi.person, "own_problem", ideathon.slug)
    assert "Full" in page and "Pick this one" not in page
    page = page_of(ravi.person, "own_problem", ideathon.slug, send={"problem": waste.pk})
    assert "Another team was faster: “Waste bins” is full now. Pick another one." in page
    assert [problem.left for problem in problems_of(ideathon)] == [0]


def test_the_problems_come_later(client, ideathon, organiser, team_of, page_of):
    ideas.add_problems(ideathon, [("Waste bins", "")])
    team, asha = team_of(ideathon, "Asha Rao", "Rockets")
    public = reverse("event_detail", args=[ideathon.slug])
    assert "Problems to pick from" in client.get(public).content.decode()
    set_rules(ideathon, problems_from=timezone.now() + timedelta(days=1))
    client.logout()
    assert "Waste bins" not in client.get(public).content.decode()
    page = page_of(asha.person, "own_team", ideathon.slug)
    assert "The problems come on" in page and "See the problems" not in page
    assert "Waste bins" not in page_of(asha.person, "own_problem", ideathon.slug)
    with pytest.raises(TeamError, match="aren't out yet"):
        ideas.pick(asha, ideathon.problems.get())
    assert "Teams see the problems from" in page_of(organiser, "event_problems", ideathon.slug)


# --- A team sends in its idea ----------------------------------------------------------------------


def test_a_team_sends_in_its_idea(ideathon, organiser, team_of, page_of, make_person):
    team, asha = team_of(ideathon, "Asha Rao", "Rockets")
    ravi = add_person(ideathon, make_person(full_name="Ravi Kumar"), source=Registration.Source.IMPORT, by=None).registration
    join(ravi, team)
    team_of(ideathon, "Kiran Das", "Comets")
    slug, idea = ideathon.slug, {"project_title": "Bins that call", "project_description": "A sensor\nin each bin.", "link": "https://example.com/slides"}
    assert "Send in your idea" in page_of(asha.person, "own_team", slug)
    assert "This field is required." in page_of(asha.person, "own_idea", slug, send={**idea, "project_title": ""})
    assert "Enter a valid URL." in page_of(asha.person, "own_idea", slug, send={**idea, "link": "javascript:alert(1)"})
    page = page_of(asha.person, "own_idea", slug, send=idea)
    assert "Everyone in Rockets can change it until the last moment." in page and "Bins that call" in page
    assert "Last changed by Asha Rao" in page and "A sensor<br>in each bin." in page and 'data-testid="send-an-idea"' not in page
    page_of(ravi.person, "own_idea", slug, send=idea)  # nothing is different
    team.refresh_from_db()
    assert team.idea_by == asha.person
    page_of(ravi.person, "own_idea", slug, send={**idea, "link": ""})
    team.refresh_from_db()
    assert team.idea_by == ravi.person and team.link == ""

    page = page_of(organiser, "event_ideas", slug)
    assert "1 of 2 teams have sent theirs in" in page and "last changed by Ravi Kumar" in page
    assert "Still missing" in page and page.index("Bins that call") < page.index("Still missing") < page.index("Comets")


def test_nothing_changes_after_the_last_moment(ideathon, organiser, team_of, page_of):
    ideas.add_problems(ideathon, [("Waste bins", "")])
    waste = ideathon.problems.get()
    team, asha = team_of(ideathon, "Asha Rao", "Rockets")
    ideas.pick(asha, waste)
    set_rules(ideathon, ideas_until=timezone.now() - timedelta(minutes=1))
    page = page_of(asha.person, "own_team", ideathon.slug)
    assert "The last moment for this was" in page and "Ask the organisers if something has to change." in page
    assert "Pick another problem" not in page and "Send in your idea" not in page
    for change in (lambda: ideas.pick(asha, waste), lambda: ideas.send_idea(asha, title="Bins", words="", link="")):
        with pytest.raises(TeamError, match="The last moment for this was"):
            change()
    ideas.change_idea(team, organiser, title="Bins", words="", link="")  # the organisers still can
    assert Team.objects.with_an_idea().get() == team


def test_a_hackathon_asks_once_its_organisers_want_it_to(make_event, organiser, team_of, page_of):
    """Its pages stay as they are until there is a list of problems, or a last moment for the projects."""
    hackathon = make_event(kind="hackathon", title="Build Day", teams=(1, 3))
    give_job(hackathon, organiser, "organiser")
    team, asha = team_of(hackathon, "Asha Rao", "Rockets")
    slug = hackathon.slug
    page = page_of(asha.person, "my_hackathon", slug)
    assert "Pick a problem" not in page and "Send in your project" not in page and "What you work on" not in page
    assert "Teams can't send in anything yet." in page_of(organiser, "event_ideas", slug)
    ideas.add_problems(hackathon, [("Waste bins", "")])
    page = page_of(asha.person, "my_hackathon", slug)
    assert "Pick a problem" in page and "Send in your project" not in page
    set_rules(hackathon, ideas_until=timezone.now() + timedelta(days=1))
    page = page_of(asha.person, "own_idea", slug, send={"project_title": "Bins that call"})
    assert "What you work on" in page and "Bins that call" in page and "Change your project" in page
    team.refresh_from_db()
    assert team.project_title == "Bins that call"


# --- How teams work here ---------------------------------------------------------------------------


def test_the_rules_for_teams(ideathon, organiser, admin_user, make_event, page_of):
    slug, form = ideathon.slug, {"smallest": 2, "largest": 4, "people_make_teams": "on", "problems_from": "", "ideas_until": ""}
    page = page_of(organiser, "team_rules", slug, query="?next=/manage/x/problems/")
    assert "People make their own teams" in page and "Teams can pick a problem and send in their idea until" in page
    late = f"{timezone.localtime(ideathon.ends_at + timedelta(hours=1)):%Y-%m-%dT%H:%M}"
    assert "Teams need some time to pick one" in page_of(organiser, "team_rules", slug, send={**form, "problems_from": late})
    soon = f"{timezone.localtime(ideathon.starts_at):%Y-%m-%dT%H:%M}"
    assert "Saved." in page_of(organiser, "team_rules", slug, send={**form, "people_make_teams": "", "ideas_until": soon})
    ideathon.refresh_from_db()
    rules = rules_of(ideathon)
    assert (rules.size, rules.people_make_teams, f"{timezone.localtime(rules.ideas_until):%Y-%m-%dT%H:%M}") == ("2 to 4", False, soon)

    hackathon = make_event(kind="hackathon")  # there, only an admin locks the teams
    give_job(hackathon, organiser, "organiser")
    assert "People make their own teams" not in page_of(organiser, "team_rules", hackathon.slug)
    page_of(organiser, "team_rules", hackathon.slug, send={**form, "people_make_teams": ""})
    hackathon.refresh_from_db()
    assert rules_of(hackathon).people_make_teams and rules_of(hackathon).size == "2 to 4"
    assert "People make their own teams" in page_of(admin_user, "team_rules", hackathon.slug)


def test_where_it_stands_on_the_event_page(ideathon, organiser, team_of, page_of):
    slug = ideathon.slug
    page = page_of(organiser, "event_home", slug)
    assert "No problems yet. Each team picks one from your list." in page and "Make the list" in page
    ideas.add_problems(ideathon, [("Waste bins", ""), ("Traffic", "")])
    team, asha = team_of(ideathon, "Asha Rao", "Rockets")
    team_of(ideathon, "Ravi Kumar", "Comets")
    ideas.pick(asha, ideathon.problems.first())
    ideas.send_idea(asha, title="Bins that call", words="", link="")
    page = page_of(organiser, "event_home", slug)
    assert "2 problems. 1 of 2 teams have picked one." in page and "1 of 2 teams have sent in their idea. They can until" in page
