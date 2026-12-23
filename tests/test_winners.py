"""The winners of an event: one person chooses them, someone else looks at them once more, and then everyone sees them."""

import re
from datetime import timedelta
from io import BytesIO

import pytest
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from access.models import EventJob
from access.services import change_job, give_job
from hackathon.models import Assignment, Criterion, Round, Team, TeamMember
from hackathon.services import save_ratings
from registrations.services import register
from results.models import Result
from results.selectors import entrants, prizes
from results.services import SameEyes, choose, hide, show

pytestmark = pytest.mark.django_db
Job, Status = EventJob.Job, Result.Status


@pytest.fixture
def ideathon(make_event, organiser):
    event = make_event(kind="ideathon", title="Idea Sprint")
    give_job(event, organiser, Job.ORGANISER)
    return event


@pytest.fixture
def team_at(make_person):
    """A team with people in it: team_at(event, "Rocket", "Asha", "Ravi")."""

    def make(event, name, *people):
        team = Team.objects.create(event=event, name=name)
        for person in people:
            TeamMember.objects.create(team=team, registration=register(event=event, person=make_person(full_name=person))[0])
        return team

    return make


@pytest.fixture
def teams(ideathon, team_at):
    return [team_at(ideathon, "Rocket", "Asha", "Ravi"), team_at(ideathon, "Comet", "Meena"), team_at(ideathon, "Lotus", "Kiran")]


@pytest.fixture
def second(ideathon, make_person):
    """Another organiser."""
    person = make_person(full_name="Second Pair")
    give_job(ideathon, person, Job.ORGANISER)
    return person


def everyone_in(team) -> list:
    return [member.registration for member in team.members.all()]


def page(event, name="") -> str:
    return reverse(f"event_winners{name and '_' + name}", args=[event.slug])


def words(html) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def filled_in(client, event) -> list[tuple[str, str]]:
    """[(the prize, who is filled in for it)] on the page that chooses the winners."""
    form = client.get(page(event, "choose")).context["form"]
    who = dict(form.forms[0].fields["winner"].choices)
    return [(line["name"].value(), who[line["winner"].value()]) for line in form]


def save(client, event, *given, follow=True):
    """Choose the winners on the website: save(client, event, ("1st place", "team-3"))."""
    data = {"prize-TOTAL_FORMS": len(given), "prize-INITIAL_FORMS": 0}
    for number, (name, winner) in enumerate(given):
        data |= {f"prize-{number}-name": name, f"prize-{number}-winner": winner}
    return client.post(page(event, "choose"), data, follow=follow)


# --- Choosing, and the second look --------------------------------------------------------------------


def test_from_choosing_to_the_event_page(client, ideathon, teams, organiser, second):
    rocket, comet, _ = teams
    public = lambda: words(client.get(ideathon.get_absolute_url()).content.decode())  # noqa: E731
    client.force_login(organiser)
    assert client.get(page(ideathon))["Location"] == page(ideathon, "choose")  # there is nothing to see yet
    answer = save(client, ideathon, ("1st place", f"team-{rocket.pk}"), ("2nd place", f"team-{comet.pk}"), ("3rd place", ""))
    said = words(answer.content.decode())
    assert "1st place Rocket Asha, Ravi 2nd place Comet Meena" in said and "3rd place" not in said
    assert "You chose these." in said and "Yes, show them" not in said
    assert "Rocket" not in public() and "Register for free" in public()

    # Whoever chose them can't put them on the page, whatever they send.
    client.post(page(ideathon, "show"))
    assert not ideathon.results.exclude(status=Status.DRAFT).exists() and "Rocket" not in public()

    client.force_login(second)
    said = words(client.get(page(ideathon)).content.decode())
    assert "Organiser One chose these. Are they right?" in said and "Yes, show them" in said
    client.post(page(ideathon, "show"))
    assert "Winners 1st place Rocket Asha, Ravi 2nd place Comet Meena" in public() and "Register for free" not in public()
    row = ideathon.results.first()
    assert (row.status, row.drafted_by, row.checked_by) == (Status.PUBLISHED, organiser, second) and row.published_at

    client.post(page(ideathon, "hide"))
    assert "Rocket" not in public() and ideathon.results.filter(status=Status.DRAFT, checked_by=None).count() == 3


def test_a_change_needs_a_second_look_again(ideathon, teams, organiser, second):
    rocket, comet, lotus = teams
    first = [("1st place", everyone_in(rocket)), ("2nd place", everyone_in(comet))]
    assert choose(ideathon, first, by=organiser)
    show(ideathon, by=second)
    kept = ideathon.results.get(registration__person__full_name="Asha")
    assert not choose(ideathon, first, by=second)  # nothing changed, so they stay on the page
    assert all(prize.is_shown for prize in prizes(ideathon))

    assert choose(ideathon, [first[0], ("2nd place", everyone_in(lotus))], by=second)
    assert [(prize.name, prize.winner, prize.is_shown) for prize in prizes(ideathon)] == [("1st place", "Rocket", False), ("2nd place", "Lotus", False)]
    assert ideathon.results.filter(pk=kept.pk).exists()  # what stays the same is the same row, with its history
    with pytest.raises(SameEyes):
        show(ideathon, by=second)
    show(ideathon, by=organiser)
    assert prizes(ideathon, only_shown=True) == prizes(ideathon) != []
    hide(ideathon)
    assert prizes(ideathon, only_shown=True) == []


def test_all_of_them_can_be_taken_away_again(client, ideathon, teams, organiser):
    client.force_login(organiser)
    save(client, ideathon, ("1st place", f"team-{teams[0].pk}"))
    answer = save(client, ideathon, ("1st place", ""), follow=False)
    assert answer["Location"] == reverse("event_home", args=[ideathon.slug]) and not ideathon.results.exists()


def test_what_is_chosen_is_filled_in_to_change_it(client, ideathon, teams, organiser):
    client.force_login(organiser)
    given = [("1st place", "Comet"), ("Best story", "Rocket"), ("Best story", "Lotus")]
    keys = {name: key for key, (name, _) in entrants(ideathon).items()}
    save(client, ideathon, *((prize, keys[team]) for prize, team in given))
    assert filled_in(client, ideathon) == [given[0], *sorted(given[1:], key=lambda one: one[1] != "Rocket")]


def test_a_prize_that_is_filled_in_wrongly(client, ideathon, teams, organiser):
    client.force_login(organiser)
    key = f"team-{teams[0].pk}"
    said = lambda *given: words(save(client, ideathon, *given).content.decode())  # noqa: E731
    assert "Give this prize a name." in said(("", key))
    assert "They have this prize already." in said(("Best idea", key), ("Best idea", key))
    assert "Select a valid choice" in said(("Best idea", "team-0"))
    assert not ideathon.results.exists()
    save(client, ideathon, ("1st place", key), ("Best idea", key))  # but a team can win twice
    assert [prize.name for prize in prizes(ideathon)] == ["1st place", "Best idea"]


# --- Who can win ----------------------------------------------------------------------------------------


def test_who_can_win_something(ideathon, teams, make_event, make_person, organiser):
    Team.objects.create(event=ideathon, name="Empty")
    register(event=ideathon, person=make_person(full_name="Nobody's"))
    assert sorted(name for name, _ in entrants(ideathon).values()) == ["Comet", "Lotus", "Rocket"]
    alone = make_event(kind="normal")  # nobody comes in a team
    for name, kl_id in (("Zoya", ""), ("Bala", "2300011111")):
        register(event=alone, person=make_person(full_name=name, student_id=kl_id))
    who = entrants(alone)
    assert [name for name, _ in who.values()] == ["Bala 2300011111", "Zoya"]
    choose(alone, [("Best talk", registrations) for _, registrations in who.values()], by=organiser)
    assert [(prize.winner, prize.is_team) for prize in prizes(alone)] == [("Bala", False), ("Zoya", False)]


def test_a_prize_for_one_person_of_a_team_names_that_person(ideathon, teams, organiser):
    Result.objects.create(event=ideathon, registration=everyone_in(teams[0])[0], position="Best speaker", rank=1, drafted_by=organiser)
    assert [(prize.winner, prize.is_team) for prize in prizes(ideathon)] == [("Asha", False)]


def test_a_page_without_anyone_who_can_win(client, ideathon, organiser):
    client.force_login(organiser)
    assert "First the teams" in client.get(page(ideathon, "choose")).content.decode()


# --- The best teams are filled in -----------------------------------------------------------------------


@pytest.fixture
def marked(ideathon, teams, make_person):
    """Two rounds with one judge: Comet is best in the first, Lotus in the second one."""
    judge = give_job(ideathon, make_person(), Job.JUDGE)[0]
    now = timezone.now()
    for position, stars in enumerate([(3, 5, 4), (3, 2, 4)], start=1):
        round_ = Round.objects.create(event=ideathon, name=f"Round {position}", position=position, opens_at=now - timedelta(hours=1))
        line = Criterion.objects.create(round=round_, label="Idea", max_marks=10)
        for team, given in zip(teams, stars):
            save_ratings(Assignment.objects.create(round=round_, faculty=judge, team=team), {line: given}, "", submit=True)
    return ideathon


def test_the_best_teams_of_the_last_round_are_filled_in(client, marked, admin_user):
    client.force_login(admin_user)
    assert "best marks in Round 2" in client.get(page(marked, "choose")).content.decode()
    assert filled_in(client, marked) == [("1st place", "Lotus"), ("2nd place", "Rocket"), ("3rd place", "Comet")]


def test_who_may_not_see_the_marks_learns_nothing_from_that_page(client, marked, organiser):
    client.force_login(organiser)  # a student
    answer = client.get(page(marked, "choose")).content.decode()
    assert "best marks" not in answer and filled_in(client, marked) == [(place, "Nobody yet") for place in ("1st place", "2nd place", "3rd place")]
    change_job(marked.jobs.organisers().get(), switches={"see_marks": True})
    assert filled_in(client, marked)[0] == ("1st place", "Lotus")


# --- Who may, and where it shows ------------------------------------------------------------------------


def test_who_may_choose_the_winners(client, ideathon, teams, make_event, make_person, organiser):
    volunteer, judge = make_person(), make_person()
    give_job(ideathon, volunteer, Job.VOLUNTEER)
    give_job(ideathon, judge, Job.JUDGE)
    for person in (volunteer, judge, make_person()):
        client.force_login(person)
        assert client.get(page(ideathon)).status_code in (403, 404)
        for name in ("choose", "show", "hide"):
            assert client.post(page(ideathon, name)).status_code in (403, 404)
    change_job(ideathon.jobs.organisers().get(), switches={"edit_event": False})
    client.force_login(organiser)
    assert client.get(page(ideathon, "choose")).status_code == 403
    session = make_event(kind="session")  # nobody wins anything there
    give_job(session, organiser, Job.ORGANISER)
    assert client.get(page(session)).status_code == 404


def test_the_winners_in_the_report_and_in_the_excel_file(client, ideathon, teams, organiser, second):
    choose(ideathon, [("1st place", everyone_in(teams[0]))], by=organiser)
    client.force_login(second)
    report = lambda: words(client.get(reverse("event_report", args=[ideathon.slug])).content.decode())  # noqa: E731
    assert "The winners (someone still has to look at them once more)" in report() and "1st place: Rocket" not in report()
    show(ideathon, by=second)
    assert "The winners (" not in report() and "Winners 1st place: Rocket" in report()

    rows = list(load_workbook(BytesIO(client.get(reverse("event_export", args=[ideathon.slug, "results"])).content))["Results"].values)
    column = rows[0].index("Team")
    assert [(row[1], row[column], row[column + 1]) for row in rows[1:]] == [("1st place", "Rocket", "Asha"), ("1st place", "Rocket", "Ravi")]
