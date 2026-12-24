"""What a judge has in the hand on the day: the list of their teams with the next one on top, and a mark sheet that the page sends along
after every star. (static/js/marks.js does the sending, and keeps the marks while there is no internet.) All names are made up."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from attendance.services import list_to_tick, make_links, note
from judging.models import Assignment
from judging.selectors import round_to_mark, rounds_to_judge
from judging.services import close_round_now, open_round_now
from teams.models import Room
from tests.marking import give, give_marks, make_round, make_teams, typed_marks
from tests.reading import words

pytestmark = pytest.mark.django_db


@pytest.fixture
def today(make_event):
    """An ideathon that is on now."""
    now = timezone.now()
    return make_event(kind="ideathon", title="Idea Sprint", starts_at=now - timedelta(hours=1), ends_at=now + timedelta(hours=5))


@pytest.fixture
def judge(today, judge_at):
    return judge_at(today, "Prof. Asha")


@pytest.fixture
def my_teams(page_of, judge):
    """The words of the judge's list."""
    return lambda query="": words(page_of(judge.person, "judge_teams", judge.event.slug, query=query))


def part(page, testid) -> str:
    """The words of one part of a page."""
    return words(page.split(f'data-testid="{testid}"', 1)[1].split("</section>", 1)[0])


# --- The list ---------------------------------------------------------------------------------------


def test_the_next_team_is_on_top_until_all_are_marked(today, judge, page_of):
    first, second = give(judge, make_round(today, "First look"), *make_teams(today, "Comet", "Rocket"))
    page = lambda: page_of(judge.person, "judge_teams", today.slug)  # noqa: E731
    assert "Next Comet Give marks" in part(page(), "next") and "0 of 2 teams marked" in words(page())
    give_marks(first)
    assert "Next Rocket Give marks" in part(page(), "next") and "1 of 2 teams marked" in words(page())
    assert "You gave 8 of 10 marks Submitted" in words(page())
    give_marks(second, submit=False)
    assert "Your marks are saved, but not submitted yet. Go on" in part(page(), "next") and "Not submitted" in words(page())
    give_marks(second)
    assert "All done. Thank you! You marked every one of your teams in First look." in part(page(), "all-done")
    assert 'data-testid="next"' not in page()


def test_numbered_teams_come_in_the_order_of_their_numbers(today, judge, my_teams):
    ten, two, nova = make_teams(today, "Ten", "Two", "Nova")
    for team, number in ((ten, "10"), (two, "2")):
        team.number = number
        team.save()
    give(judge, make_round(today), nova, ten, two)
    page = my_teams().split("All your teams", 1)[1]
    assert page.index("2. Two") < page.index("10. Ten") < page.index("Nova")


def test_a_judge_sees_who_is_here(today, judge, team_of, place_of, organiser, my_teams, page_of):
    """The judge marks a team that is here first."""
    comet, asha = team_of(today, "Asha Rao", "Comet")
    rocket, kiran = team_of(today, "Kiran Das", "Rocket")
    give(judge, make_round(today), comet, rocket)
    assert "here" not in my_teams()  # nobody has ticked a name yet
    note(list_to_tick(today), kiran, True, by=organiser)
    page = my_teams()
    assert "Next Rocket Everyone is here" in page and "Comet Asha Rao Nobody is here yet To mark" in page
    note(list_to_tick(today), asha, True, by=organiser)
    assert "Next Comet Everyone is here" in my_teams()
    sheet = words(page_of(judge.person, "judge_sheet", Assignment.objects.get(team=comet).pk))
    assert "Comet Everyone is here" in sheet and "In the team Asha Rao Here" in sheet
    today.starts_at, today.ends_at = (timezone.now() + timedelta(days=days) for days in (2, 3))
    today.save()
    assert "here" not in my_teams()  # the ticks say nothing about another day


def test_with_rooms_the_last_list_of_the_classroom_counts(make_event, judge_at, team_of, organiser, page_of):
    now = timezone.now()
    hack = make_event(kind="hackathon", title="Hack", starts_at=now - timedelta(days=1), ends_at=now + timedelta(hours=5))
    (nova, asha), room, judge = team_of(hack, "Asha Rao", "Nova"), Room.objects.create(event=hack, name="R206"), judge_at(hack)
    nova.room = room
    nova.save()
    give(judge, make_round(hack), nova)
    says = lambda: words(page_of(judge.person, "judge_teams", hack.slug))  # noqa: E731
    lists = [make_links(hack, [room], name, opens, 10, by=organiser)[0]
             for name, opens in (("Yesterday", now - timedelta(days=1)), ("Morning", now - timedelta(minutes=2)), ("Lunch", now - timedelta(minutes=1)))]
    note(lists[0], asha, True, by=organiser)
    assert "here" not in says() and "Your teams are in R206 ." in says()
    note(lists[1], asha, True, by=organiser)
    assert "Everyone is here" in says()
    note(lists[2], asha, False, by=organiser)
    assert "Nobody is here yet" in says()


def test_a_round_that_is_not_open(today, judge, my_teams, page_of):
    teams, soon = make_teams(today, "Comet", "Rocket"), timezone.now() + timedelta(hours=1)
    round_ = make_round(today, "First look", opens_at=soon, closes_at=soon + timedelta(hours=1))
    first, _ = give(judge, round_, *teams)
    page = my_teams()
    assert "First look opens" in page and "You can look at your teams already." in page and "Give marks" not in page
    assert "<fieldset disabled>" in page_of(judge.person, "judge_sheet", first.pk)
    open_round_now(round_)
    give_marks(first)
    close_round_now(round_)
    page = my_teams()
    assert "Marking for First look is closed." in page and "1 of your teams has no marks from you." in page and "Give marks" not in page


def test_the_page_shows_the_round_that_needs_marks(today, judge, my_teams):
    teams = make_teams(today, "Comet")
    [first], [final] = (give(judge, make_round(today, name), *teams) for name in ("First look", "Final"))
    rounds = lambda: rounds_to_judge(judge)  # noqa: E731
    assert round_to_mark([]) is None and round_to_mark(rounds()).round == first.round
    assert "First look is open" in my_teams() and "Final is open" in my_teams(f"?round={final.round_id}")
    give_marks(first)
    assert round_to_mark(rounds()).round == final.round and "Final is open" in my_teams()
    give_marks(final)
    assert round_to_mark(rounds()).round == first.round  # both are done, and both are still open
    close_round_now(first.round)
    assert round_to_mark(rounds()).round == final.round


def test_a_judge_without_teams(judge, my_teams):
    make_round(judge.event)
    assert "You have no teams yet" in my_teams()


# --- Marks that save themselves ---------------------------------------------------------------------


@pytest.fixture
def sheet(client, today, judge):
    """An open mark sheet of the judge, who is signed in."""
    client.force_login(judge.person)
    return give(judge, make_round(today, "Final", ("Idea", 10), ("Pitch", 20)), *make_teams(today, "Comet"))[0]


@pytest.fixture
def send(client, sheet):
    """What the page sends by itself after a change: send(4, None, remarks="Good")."""

    def post(*stars, **boxes):
        lines = sheet.round.criteria.all()
        data = {f"c_{line.pk}": n for line, n in zip(lines, stars) if n} | {"remarks": ""} | boxes
        answer = client.post(reverse("judge_sheet", args=[sheet.pk]), data, headers={"accept": "application/json"})
        sheet.refresh_from_db()
        return answer

    return post


def test_a_star_is_saved_without_a_button(client, sheet, send):
    answer = send(4, None)
    assert answer.status_code == 200 and sheet.total() == 8 and not sheet.is_submitted
    page = client.get(reverse("judge_sheet", args=[sheet.pk])).content.decode()
    assert f'data-saved-at="{answer.json()["saved_at"]}"' in page
    assert send(4, 5, remarks="Clear and short").json() != answer.json()
    assert sheet.total() == 28 and sheet.remarks == "Clear and short" and not sheet.is_submitted


def test_only_what_is_new_is_stored(sheet, send):
    before = send(4, 3, remarks="Good").json()
    history = lambda: (sheet.events.count(), [score.events.count() for score in sheet.scores.order_by("criterion")])  # noqa: E731
    stored = history()
    assert send(4, 3, remarks="Good").json() == before and history() == stored
    send(4, 2, remarks="Good")
    assert history() == (stored[0] + 1, [1, 2])


def test_a_line_without_stars_keeps_what_it_has(sheet, send):
    idea, pitch = sheet.round.criteria.all()
    typed_marks(sheet, {idea: "7.5"})
    send(None, 4)
    assert sheet.total() == Decimal("23.5") and sheet.scores.get(criterion=idea).rating is None


def test_why_marks_are_not_saved(client, today, sheet, send, judge_at):
    close_round_now(sheet.round)
    answer = send(4, 4)
    assert answer.status_code == 409 and answer.json() == {"why": "Marking for Final is closed.", "is_submitted": False}
    open_round_now(sheet.round)
    give_marks(sheet)
    answer = send(1, 1)
    assert answer.status_code == 409 and answer.json()["is_submitted"] and "already submitted" in answer.json()["why"]
    assert sheet.total() == 24
    assert send(9, 9).json() == {"why": "Idea: Choose from 1 to 5 stars."}
    client.force_login(judge_at(today, "Prof. Ravi").person)
    assert send(1, 1).status_code == 404
    client.logout()
    assert send(1, 1).status_code == 302


def test_a_judge_hands_the_sheet_in(client, today, sheet):
    address, (idea, pitch) = reverse("judge_sheet", args=[sheet.pk]), sheet.round.criteria.all()
    page = client.post(address, {f"c_{idea.pk}": 4, "submit": ""}).content.decode()
    assert "Choose stars before submitting." in page and not Assignment.objects.get().is_submitted
    answer = client.post(address, {f"c_{idea.pk}": 4, f"c_{pitch.pk}": 5, "submit": ""}, follow=True)
    assert answer.redirect_chain == [(reverse("judge_teams", args=[today.slug]), 302)]
    assert "Marks for Comet submitted." in words(answer.content.decode()) and "data-is-submitted" in answer.content.decode()
    page = client.get(address).content.decode()
    assert "Submitted" in page and "<fieldset disabled>" in page and "data-is-submitted" in page and "Submit marks" not in page
