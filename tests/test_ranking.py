"""Who is best: the last round decides, or all rounds together. The marks page, the page that chooses the winners and the Excel
file all say the same."""

from decimal import Decimal

import pytest
from django.urls import reverse

from access.services import give_job
from home.exports import build_export
from judging import rubric
from judging.rubric import copy_rubric, decide
from judging.selectors import ranking
from registrations.services import register
from teams.models import TeamMember
from tests.excel import rows_of
from tests.marking import give, give_marks, make_round, make_teams
from tests.reading import words

pytestmark = pytest.mark.django_db


@pytest.fixture
def marked(make_event, make_person, judge_at):
    """An event whose teams got these stars in its rounds: marked("pitching", Rocket=(5, 3), Comet=(3, 4)). None: no marks there."""

    def make(kind="ideathon", **stars):
        event = make_event(kind=kind, title="Idea Sprint")
        judge, names = judge_at(event), ["First look", "Semi-final", "Final"]
        rounds = max(len(given) for given in stars.values())
        rounds = [make_round(event, name) for name in names[:rounds - 1] + names[-1:]]
        for team, given in zip(make_teams(event, *stars), stars.values()):
            person = make_person(full_name=f"Someone of {team.name}")
            TeamMember.objects.create(team=team, registration=register(event=event, person=person)[0], is_leader=True)
            for round_, many in zip(rounds, given):
                if many is not None:
                    give_marks(*give(judge, round_, team), many)
        return event

    return make


def count_all(event, *weights) -> None:
    """All rounds of the event count: this much, or else the same."""
    settings = rubric.settings_for(event)
    settings.all_rounds_count = True
    settings.save()
    for round_, weight in zip(event.rounds.all(), weights):
        round_.weight = Decimal(weight)
        round_.save()


def places(event) -> list[tuple]:
    return [(row.place, row.team.name, row.total and float(row.total)) for row in ranking(event)]


def filled_in(client, event) -> list[str]:
    """Who stands on the page that chooses the winners: first, second, third."""
    answer = client.get(reverse("event_winners_choose", args=[event.slug]))
    names = dict(answer.context["form"].forms[0].fields["winner"].choices)
    return [names[line["winner"].value()] for line in answer.context["form"]]


# --- The rule -------------------------------------------------------------------------------------------


def test_the_last_round_decides(marked):
    """Lotus had the best marks before, but in the final Comet was better. Nova never got there, and Orbit has no marks."""
    event = marked(Rocket=(4, 3), Comet=(3, 4), Lotus=(5, 2), Nova=(5, None), Orbit=(None, None))
    assert places(event) == [(1, "Comet", None), (2, "Rocket", None), (3, "Lotus", None), (4, "Nova", None), (0, "Orbit", None)]


def test_all_rounds_together(marked):
    event = marked(Rocket=(4, 3), Comet=(3, 4), Lotus=(5, 3), Nova=(5, None))
    count_all(event)
    assert places(event) == [(1, "Lotus", 80), (2, "Comet", 70), (2, "Rocket", 70), (4, "Nova", None)]
    count_all(event, "0.25", "0.75")
    assert places(event) == [(1, "Comet", 75), (2, "Lotus", 70), (3, "Rocket", 65), (4, "Nova", None)]


def test_three_rounds_that_count_the_same(marked):
    """A third is not 0.33: full marks everywhere are 100. At a hackathon three rounds count 25, 35 and 40."""
    event, hack = marked(Rocket=(5, 5, 5), Comet=(5, 5, 4)), marked("hackathon", Rocket=(5, 5, 5), Comet=(5, 5, 4))
    count_all(event)
    assert places(event) == [(1, "Rocket", 100), (2, "Comet", 93.33)] and places(hack) == [(1, "Rocket", 100), (2, "Comet", 92)]


def test_marks_count_only_while_the_team_is_in_the_round(marked, admin_user):
    """A judge gave Lotus marks in the final, and then an admin chose others for it."""
    event = marked(Rocket=(4, 3), Lotus=(5, 5))
    teams = {team.name: team for team in event.teams.all()}
    decide(event.rounds.first(), teams.values(), [teams["Rocket"]], by=admin_user)
    assert places(event) == [(1, "Rocket", None), (2, "Lotus", None)]


def test_the_rule_comes_with_the_rounds_of_another_event(marked, make_event):
    old = marked(Rocket=(4, 3))
    count_all(old, "0.40", "0.60")
    new, hack = make_event(kind="pitching"), make_event(kind="hackathon")
    for event in (new, hack):
        copy_rubric(old, event)
        assert [float(round_.weight) for round_ in event.rounds.all()] == [0.4, 0.6] and rubric.settings_for(event).all_rounds_count
    copy_rubric(marked("pitching", Rocket=(4, 3)), hack)  # there, the last round decides
    assert rubric.settings_for(hack).all_rounds_count


# --- Where it shows -------------------------------------------------------------------------------------


def test_the_winners_are_filled_in_by_the_same_rule(client, marked, admin_user):
    client.force_login(admin_user)
    event = marked(Rocket=(4, 3), Comet=(3, 4), Lotus=(5, 2), Nova=(5, None))
    assert filled_in(client, event) == ["Comet", "Rocket", "Lotus"]
    assert "The teams with the best marks in Final are filled in." in words(client.get(reverse("event_winners_choose", args=[event.slug])).content.decode())
    count_all(event, "0.90", "0.10")
    assert filled_in(client, event) == ["Lotus", "Rocket", "Comet"]
    assert "best marks in all rounds together" in client.get(reverse("event_winners_choose", args=[event.slug])).content.decode()


def test_a_person_decides_between_teams_with_the_same_marks(client, marked, admin_user):
    client.force_login(admin_user)
    event = marked(Rocket=(4,), Comet=(4,), Lotus=(3,), Nova=(2,))
    assert filled_in(client, event) == ["Nobody yet", "Nobody yet", "Lotus"]
    said = words(client.get(reverse("event_winners_choose", args=[event.slug])).content.decode())
    assert "Comet and Rocket have the same marks, so you choose their places." in said
    assert filled_in(client, marked(Rocket=(5,), Comet=(4,), Lotus=(4,), Nova=(4,))) == ["Rocket", "Nobody yet", "Nobody yet"]


def test_the_winners_page_says_when_marks_are_missing(client, marked, admin_user, judge_at):
    client.force_login(admin_user)
    event = marked(Rocket=(4,), Comet=(3,))
    page = lambda: words(client.get(reverse("event_winners_choose", args=[event.slug])).content.decode())  # noqa: E731
    assert "not in yet" not in page()
    give(judge_at(event, "Prof. Late"), event.rounds.get(), event.teams.first())
    assert "1 mark sheet is not in yet, so this can still change." in page()


def test_the_marks_page_has_all_rounds_together(client, marked, admin_user):
    client.force_login(admin_user)
    event = marked(Rocket=(4, 3), Comet=(3, 5), Nova=(5, None))
    url = reverse("event_marks", args=[event.slug])
    assert "All rounds" not in client.get(url).content.decode()  # the last round decides, and the page shows that one
    count_all(event)
    said = words(client.get(url).content.decode())
    assert "Every round counts the same." in said and "1 Comet First look 60 · Final 100 80 out of 100" in said
    assert "2 Rocket First look 80 · Final 60 70 out of 100" in said and "3 Nova First look 100 · Final –" in said
    count_all(event, "0.30", "0.70")
    assert "First look counts 30%, Final counts 70%." in words(client.get(url).content.decode())
    one_round = client.get(url, {"round": event.rounds.first().pk}).content.decode()
    assert "All rounds" in one_round and "Prof. One" in one_round


def test_the_excel_file_has_the_same_order(marked, admin_user):
    event = marked(Rocket=(4, 3), Comet=(3, 4), Lotus=(5, 2), Orbit=(None, None))
    of_teams = lambda: rows_of(build_export(event, "marks", admin_user)[1], "Final")  # noqa: E731
    heading, *rows = of_teams()
    assert heading[2:6] == ("First look (out of 100)", "Final (out of 100)", "Rank", "Furthest round reached")
    assert [(row[0], *row[2:5]) for row in rows] == [("Comet", 60, 80, 1), ("Rocket", 80, 60, 2), ("Lotus", 100, 40, 3), ("Orbit", None, None, None)]
    count_all(event)
    heading, *rows = of_teams()
    assert heading[4:6] == ("Weighted total (out of 100)", "Rank")
    assert [(row[0], *row[4:6]) for row in rows] == [("Comet", 70, 1), ("Lotus", 70, 1), ("Rocket", 70, 1), ("Orbit", None, None)]


# --- The question on "All the mark sheets" --------------------------------------------------------------


@pytest.fixture
def ask(client, marked, admin_user):
    """The page of an event with two rounds, and what it says after somebody sent it."""
    event = marked(Rocket=(4, 3))
    client.force_login(admin_user)
    url, (first, final) = reverse("event_mark_sheets", args=[event.slug]), event.rounds.all()

    def send(count, *shares):
        data = {"eliminate_teams": "on", "all_rounds_count": count} | dict(zip((f"share_{first.pk}", f"share_{final.pk}"), shares))
        return words(client.post(url, data, follow=True).content.decode()), rubric.settings_for(event), [round_.weight for round_ in event.rounds.all()]

    return send


def test_say_which_team_is_the_best_one(ask):
    said, settings, weights = ask(True, 40, 60)
    assert "Saved." in said and settings.all_rounds_count and weights == [Decimal("0.40"), Decimal("0.60")]
    assert ask(False, "", "")[1:] == (settings, weights) and not rubric.settings_for(settings.event).all_rounds_count  # they are still there if it changes back
    assert ask(True, "", "")[2] == [None, None]


@pytest.mark.parametrize("shares, now", [((40, 50), 90), ((40, ""), 40), ((60, 60), 120)])
def test_the_rounds_have_to_count_100_together(ask, shares, now):
    said, settings, weights = ask(True, *shares)
    assert f"Together the rounds have to count 100. They count {now} now." in said
    assert not settings.all_rounds_count and weights == [None, None]


def test_with_one_round_there_is_nothing_to_ask(client, marked, organiser, make_event):
    event = marked("pitching", Rocket=(4,))
    give_job(event, organiser, "organiser", switches={"manage_fields": True})
    client.force_login(organiser)
    assert "Which team is the best one?" not in client.get(reverse("event_mark_sheets", args=[event.slug])).content.decode()
