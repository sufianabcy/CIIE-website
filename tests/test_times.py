"""A time for each team: working the times out, moving them on the day, and who sees them where. All names are made up."""

import random
from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from access.models import EventJob
from access.services import change_job, give_job
from hackathon.models import Assignment, RoundOutcome
from teams.models import Room
from teams.services import leave
from times import services
from times.models import TeamTime
from times.planning import plan
from times.selectors import clashes, next_time_of, queues, times_in, times_of, without_a_time
from times.services import TimesError
from tests.reading import words

Job = EventJob.Job
STAGE, HALL = "Open Air Theatre", "Seminar Hall 2"


# --- Working them out ------------------------------------------------------------------------------


NINE = datetime(2027, 1, 10, 9, 0)


def a_team(number, room=None):
    return SimpleNamespace(pk=number, room_id=room)


def planned(teams, judges=None, *, minutes=10, places=(STAGE,), pause=None) -> list[tuple]:
    """[(minutes after nine, the team's number, its place)], the first one first"""
    found = plan(teams, judges or {}, start=NINE, minutes=minutes, places=list(places), pause=pause)
    return sorted((int((turn - NINE).total_seconds() // 60), team.pk, place) for team, turn, place in found)


def test_one_place_has_one_team_after_another():
    assert planned([a_team(1), a_team(2), a_team(3)]) == [(0, 1, STAGE), (10, 2, STAGE), (20, 3, STAGE)]


def test_two_places_have_two_teams_at_the_same_time():
    teams = [a_team(number) for number in range(1, 6)]
    assert planned(teams, places=[STAGE, HALL]) == [(0, 1, STAGE), (0, 2, HALL), (10, 3, STAGE), (10, 4, HALL), (20, 5, STAGE)]


def test_nobody_is_on_in_the_break():
    teams = [a_team(number) for number in range(1, 5)]
    pause = (NINE + timedelta(minutes=25), NINE + timedelta(minutes=40))
    assert [at for at, _, _ in planned(teams, pause=pause)] == [0, 10, 40, 50]  # the third would still be on when the break starts
    whole = (NINE + timedelta(minutes=20), NINE + timedelta(minutes=30))
    assert [at for at, _, _ in planned(teams, pause=whole)] == [0, 10, 30, 40]


def test_a_judge_is_with_one_team_at_a_time_and_stays_in_one_place():
    teams = [a_team(number) for number in range(1, 5)]
    # Teams 1 and 2 have the same judge, so team 3 is on first in the other place.
    assert planned(teams, {1: ["Nisha"], 2: ["Nisha"], 3: ["Arjun"], 4: ["Arjun"]}, places=[STAGE, HALL]) == [
        (0, 1, STAGE), (0, 3, HALL), (10, 2, STAGE), (10, 4, HALL)]


@pytest.mark.parametrize("seed", range(8))
def test_every_team_is_on_once_whoever_marks_it(seed):
    chance = random.Random(seed)
    teams = [a_team(number) for number in range(1, 40)]
    judges = {team.pk: chance.sample(["Nisha", "Arjun", "Kavya", "Sita", "Dev"], chance.randint(0, 3)) for team in teams}
    places = [f"Room {number}" for number in range(1, chance.randint(2, 5))]
    turns = planned(teams, judges, places=places)
    assert sorted(number for _, number, _ in turns) == [team.pk for team in teams]
    for at in {at for at, _, _ in turns}:
        now = [(number, place) for when, number, place in turns if when == at]
        assert len({place for _, place in now}) == len(now) <= len(places)
        assert max(Counter(judge for number, _ in now for judge in judges[number]).values(), default=0) <= 1


def test_the_judges_go_around_when_the_teams_stay_in_their_rooms():
    teams = [a_team(1, room=1), a_team(2, room=1), a_team(3, room=2)]
    judges = {1: ["Nisha"], 2: ["Arjun"], 3: ["Nisha"]}
    assert planned(teams, judges, places=[]) == [(0, 1, ""), (0, 2, ""), (10, 3, "")]
    # While nobody marks them, the teams of a room come one after another.
    assert planned(teams, places=[]) == [(0, 1, ""), (0, 3, ""), (10, 2, "")]


# --- Giving and moving them ------------------------------------------------------------------------


@pytest.fixture
def pitching(make_event, organiser):
    """In three days at ten o'clock: three teams, and a round that is open all the while."""
    day = (timezone.localtime() + timedelta(days=3)).replace(hour=10, minute=0, second=0, microsecond=0)
    event = make_event(kind="pitching", title="Pitch Night", venue=STAGE, teams=(1, 3), starts_at=day, ends_at=day + timedelta(hours=3))
    give_job(event, organiser, Job.ORGANISER)
    event.rounds.create(name="First pitch", opens_at=event.starts_at, closes_at=event.ends_at)
    return event


@pytest.fixture
def first_round(pitching):
    return pitching.rounds.get()


@pytest.fixture
def teams(pitching, team_of):
    return [team_of(pitching, person, team)[0] for person, team in (("Asha Rao", "Apple"), ("Ravi Kumar", "Banana"), ("Neha Joshi", "Cherry"))]


@pytest.fixture
def judge_of(make_person):
    """A judge who marks these teams in this round."""

    def make(round_, *teams, name="Meera Iyer"):
        row, _ = give_job(round_.event, make_person(full_name=name), Job.JUDGE)
        for team in teams:
            Assignment.objects.create(round=round_, faculty=row, team=team)
        return row

    return make


@pytest.fixture
def rooms(first_round, teams):
    """Apple and Cherry sit in the first of them, and Banana in the other."""
    event = first_round.event
    event.blocks = [*event.blocks, "rooms"]
    event.save()
    rooms = [Room.objects.create(event=event, name=name) for name in ("L501", "L502")]
    for team, room in zip(teams, (rooms[0], rooms[1], rooms[0])):
        team.room = room
        team.save()
    return rooms


def at(event, hour) -> str:
    """This hour on the first day of the event, as a box for a day and a time takes it."""
    return f"{timezone.localtime(event.starts_at):%Y-%m-%d}T{hour}"


def give(round_, *, after=0, minutes=10, places=(STAGE,), **how) -> list[TeamTime]:
    """Times from so many minutes after the event starts."""
    return services.give_times(round_.event, round_, start=round_.event.starts_at + timedelta(minutes=after), minutes=minutes, places=places, **how)


def the_times(round_) -> list[str]:
    """["10:00 Apple, Open Air Theatre"]"""
    return [f"{timezone.localtime(time.starts_at):%H:%M} {time.team.name}, {time.where}" for time in times_in(round_.event, round_)]


def test_every_team_with_people_in_it_gets_a_time(first_round, teams, team_of):
    leave(team_of(first_round.event, "Imran Khan", "Nobody left")[1])
    give(first_round)
    assert the_times(first_round) == [f"10:00 Apple, {STAGE}", f"10:10 Banana, {STAGE}", f"10:20 Cherry, {STAGE}"]
    # Once more, and the new times take the place of the old ones.
    give(first_round, after=60, minutes=5, places=[STAGE, HALL])
    assert the_times(first_round) == [f"11:00 Apple, {STAGE}", f"11:00 Banana, {HALL}", f"11:05 Cherry, {STAGE}"]


def test_there_is_nothing_to_give_without_teams(first_round):
    with pytest.raises(TimesError, match="There is no team with people in it yet."):
        give(first_round)
    with pytest.raises(TimesError, match="Give the teams their times first."):
        services.give_the_rest(first_round.event, first_round)


def test_the_order_can_be_mixed(first_round, team_of):
    for number in range(12):
        team_of(first_round.event, f"Person {number}", f"Team {number:02}")
    give(first_round)
    in_order = the_times(first_round)
    assert [one.split(" ", 1)[1] for one in in_order] == [f"Team {number:02}, {STAGE}" for number in range(12)]
    for _ in range(5):  # the chance that five mixes all leave the order as it was is very small
        give(first_round, mixed=True)
        if the_times(first_round) != in_order:
            break
    else:
        pytest.fail("The order never changed.")


def test_a_team_has_one_time_in_a_round(first_round, teams):
    give(first_round)
    time = TeamTime.objects.filter(team=teams[0]).get()
    second = TeamTime(team=teams[0], round=first_round, starts_at=time.starts_at, minutes=5)
    with pytest.raises(TimesError, match="This team just got a time from someone else."):
        services.save_time(second)
    TeamTime.objects.create(team=teams[0], round=None, starts_at=time.starts_at, minutes=5)
    with pytest.raises(IntegrityError), transaction.atomic():
        TeamTime.objects.create(team=teams[0], round=None, starts_at=time.starts_at, minutes=5)


def test_teams_that_come_later_are_on_after_the_last_one(first_round, teams, team_of):
    give(first_round, places=[STAGE, HALL])
    team_of(first_round.event, "Imran Khan", "Damson"), team_of(first_round.event, "Divya Nair", "Elder")
    assert [team.name for team in without_a_time(first_round.event, first_round)] == ["Damson", "Elder"]
    services.give_the_rest(first_round.event, first_round)
    assert the_times(first_round)[3:] == [f"10:20 Damson, {STAGE}", f"10:20 Elder, {HALL}"]
    assert without_a_time(first_round.event, first_round) == []


def test_when_it_runs_late_everyone_after_that_moves(first_round, teams):
    apple, banana, cherry = give(first_round, places=[STAGE, HALL])
    assert services.move_from(cherry, 15) == 1
    assert services.move_from(banana, 5, everywhere=False) == 1
    assert the_times(first_round) == [f"10:00 Apple, {STAGE}", f"10:05 Banana, {HALL}", f"10:25 Cherry, {STAGE}"]
    apple.refresh_from_db()
    assert services.move_from(apple, -5) == 3
    assert the_times(first_round) == [f"09:55 Apple, {STAGE}", f"10:00 Banana, {HALL}", f"10:20 Cherry, {STAGE}"]


def test_two_teams_swap(first_round, teams):
    apple, _, cherry = give(first_round, places=[STAGE, HALL])
    services.swap(apple, cherry)
    assert the_times(first_round) == [f"10:00 Cherry, {STAGE}", f"10:00 Banana, {HALL}", f"10:10 Apple, {STAGE}"]


def test_a_team_that_didnt_go_on_has_no_time_in_the_next_round(first_round, teams, admin_user):
    event = first_round.event
    final = event.rounds.create(name="Final", position=2)
    give(final)
    assert len(times_in(event, final)) == 3  # it isn't decided yet who goes on
    for team, goes_on in zip(teams, (True, False, True)):
        RoundOutcome.objects.create(round=first_round, team=team, advanced=goes_on, decided_by=admin_user)
    assert the_times(final) == [f"10:00 Apple, {STAGE}", f"10:20 Cherry, {STAGE}"]
    assert final not in times_of(teams[1]) and times_of(teams[2])[final].ahead == 1
    give(final)
    assert the_times(final) == [f"10:00 Apple, {STAGE}", f"10:10 Cherry, {STAGE}"]


def test_an_event_without_judges_has_one_set_of_times(make_event, organiser, team_of, page_of):
    event = make_event(kind="ideathon", title="Open Stage", venue=HALL, teams=(1, 3))
    give_job(event, organiser, Job.ORGANISER)
    event.blocks = [block for block in event.blocks if block not in ("judges", "rounds")] + ["times"]
    event.save()
    place = team_of(event, "Asha Rao", "Apple")[1]
    page = page_of(organiser, "event_times_give", event.slug, send={"start": at(event, "18:00"), "minutes": "8", "places": HALL})
    assert "1 team, from 6:00 PM to 6:08 PM." in page and "the judges see" not in page
    assert next_time_of(place).round is None
    assert "Your team is on at <strong>6:00 PM</strong>, Seminar Hall 2" in page_of(place.person, "my_events")


# --- What doesn't fit ------------------------------------------------------------------------------


def what_is_wrong(round_) -> list[str]:
    return clashes(round_.event, round_, queues(round_.event, round_))


def test_nothing_is_wrong_with_times_that_were_worked_out(first_round, teams, judge_of):
    judge_of(first_round, *teams)
    give(first_round, places=[STAGE, HALL])
    assert the_times(first_round) == [f"10:00 Apple, {STAGE}", f"10:10 Banana, {STAGE}", f"10:20 Cherry, {STAGE}"]
    assert what_is_wrong(first_round) == []


def test_two_teams_at_once(first_round, teams, judge_of):
    judge_of(first_round, *teams[:2])
    _, banana, cherry = give(first_round)
    TeamTime.objects.filter(pk=banana.pk).update(starts_at=banana.starts_at - timedelta(minutes=5), place=HALL)
    TeamTime.objects.filter(pk=cherry.pk).update(starts_at=cherry.starts_at - timedelta(minutes=12))
    assert what_is_wrong(first_round) == [
        f"{STAGE} has two teams at once: Apple and Cherry, at 10:08 AM.", "Meera Iyer has two teams at once: Apple and Banana, at 10:05 AM."]


def test_teams_in_their_own_room_are_not_in_each_others_way(first_round, teams, rooms, judge_of):
    judge_of(first_round, teams[0])
    judge_of(first_round, teams[2], name="Kavya Iyer")
    give(first_round, places=[])
    assert the_times(first_round) == ["10:00 Apple, L501", "10:00 Banana, L502", "10:00 Cherry, L501"]
    assert what_is_wrong(first_round) == []
    TeamTime.objects.filter(team__in=[teams[0], teams[2]]).update(place=HALL)
    assert what_is_wrong(first_round) == [f"{HALL} has two teams at once: Apple and Cherry, at 10:00 AM."]


def test_the_round_has_to_be_open(first_round, teams):
    event = first_round.event
    give(first_round, after=-30, minutes=90)
    day = f"{timezone.localtime(event.starts_at):%a} {timezone.localtime(event.starts_at).day} {timezone.localtime(event.starts_at):%b}"
    why = "Judges can give marks only while the round is open."
    assert what_is_wrong(first_round) == [
        f"First pitch opens on {day}, 10:00 AM, but the first team is on at 9:30 AM. {why}",
        f"First pitch closes on {day}, 1:00 PM, but the last team is on until 2:00 PM. {why}"]
    event.rounds.update(opens_at=None, closes_at=None)
    first_round.refresh_from_db()
    assert what_is_wrong(first_round) == [
        f"The event starts on {day}, 10:00 AM, but the first team is on at 9:30 AM.",
        f"The event ends on {day}, 1:00 PM, but the last team is on until 2:00 PM."]


# --- The organisers' pages -------------------------------------------------------------------------


def turns(page) -> list[str]:
    """The words of each turn on the page Times."""
    return [words(part.split("</li>")[0]) for part in page.split('data-testid="turn">')[1:]]


def test_giving_the_times_and_seeing_them(first_round, teams, judge_of, organiser, page_of):
    slug = first_round.event.slug
    assert "Say when the first team is on, and how long each one has." in page_of(organiser, "event_times", slug)
    stop = page_of(organiser, "event_home", slug)
    assert "No times yet." in stop and "Give every team a time" in stop
    boxes = page_of(organiser, "event_times_give", slug)
    start = timezone.localtime(first_round.opens_at)
    assert f'value="{start:%Y-%m-%dT%H:%M}"' in boxes and STAGE in boxes and "3 teams have no judge in First pitch yet" in words(boxes)
    judge_of(first_round, *teams)
    answers = {"start": f"{start:%Y-%m-%dT%H:%M}", "minutes": "15", "places": f"{STAGE}\n {STAGE.lower()} \n", "pause_from": "10:15", "pause_until": "10:30"}
    page = page_of(organiser, "event_times_give", slug, send=answers)
    assert "3 teams, from 10:00 AM to 11:00 AM." in page and "Times" in page
    assert turns(page) == ["10:00 AM Apple Meera Iyer", "10:30 AM Banana Meera Iyer", "10:45 AM Cherry Meera Iyer"]
    assert "Nobody until 10:30 AM" in page and 'data-testid="clashes"' not in page and 'data-testid="rest"' not in page
    assert "First pitch: 3 teams, from" in words(page_of(organiser, "event_home", slug))
    # Another time the button says what happens to the times there are.
    again = page_of(organiser, "event_times_give", slug)
    assert "Give them new times" in again and "New ones take their place." in again


@pytest.mark.parametrize("answers, why", [
    ({"start": ""}, "This field is required."),
    ({"minutes": "0"}, "Ensure this value is greater than or equal to 1."),
    ({"places": ""}, "This field is required."),
    ({"places": "x" * 101}, "A place can have at most 100 letters."),
    ({"pause_from": "11:00"}, "Say when the break starts and when it ends, or leave both empty."),
    ({"pause_from": "11:00", "pause_until": "10:30"}, "The break has to end after it starts."),
])
def test_what_is_missing_is_said_next_to_its_box(first_round, teams, organiser, page_of, answers, why):
    event = first_round.event
    page = page_of(organiser, "event_times_give", event.slug, send={"start": at(event, "10:00"), "minutes": "10", "places": STAGE, **answers})
    assert why in page and not TeamTime.objects.exists()


def test_judges_who_are_shared_leave_places_empty(first_round, teams, judge_of, organiser, page_of):
    judge_of(first_round, *teams)
    answers = {"start": at(first_round.event, "10:00"), "minutes": "10", "places": f"{STAGE}\n{HALL}"}
    page = page_of(organiser, "event_times_give", first_round.event.slug, send=answers)
    assert "Some places are empty for a while" in page and "3 teams, from 10:00 AM to 10:30 AM." in page


def test_moving_everyone_from_the_page(first_round, teams, organiser, page_of):
    slug = first_round.event.slug
    apple, banana, _ = give(first_round)
    page = page_of(organiser, "event_times_move", slug, send={"first": banana.pk, "minutes": "20", "way": "later"})
    assert "2 teams are on 20 minutes later now." in page and turns(page) == ["10:00 AM Apple", "10:30 AM Banana", "10:40 AM Cherry"]
    page = page_of(organiser, "event_times_move", slug, send={"first": apple.pk, "minutes": "1", "way": "earlier"})
    assert "3 teams are on 1 minute earlier now." in page and turns(page)[0] == "9:59 AM Apple"
    assert "Choose a team, and how many minutes." in page_of(organiser, "event_times_move", slug, send={"first": "999999", "minutes": "20"})


def test_one_team_by_hand(first_round, teams, team_of, organiser, page_of):
    event, (apple, *_) = first_round.event, teams
    give(first_round)
    page = page_of(organiser, "event_team_time", event.slug, apple.pk, send={"starts_at": at(event, "17:30"), "minutes": "5", "place": HALL})
    assert "Apple is on at 5:30 PM." in page and HALL in page
    page = page_of(organiser, "event_team_time", event.slug, apple.pk)
    assert "Or swap with another team" in page
    banana = TeamTime.objects.get(team=teams[1])
    page = page_of(organiser, "event_team_time", event.slug, apple.pk, send={"do": "swap", "other": banana.pk})
    assert "Apple is on at 10:10 AM now, and Banana at 5:30 PM." in page
    # A team that came later gets its first time on the same page.
    late = team_of(event, "Imran Khan", "Damson")[0]
    page = page_of(organiser, "event_times", event.slug)
    assert "1 team has no time yet" in words(page) and "Put it after the last one" in page
    assert "swap" not in page_of(organiser, "event_team_time", event.slug, late.pk)
    assert "Damson is on at 11:00 AM." in page_of(
        organiser, "event_team_time", event.slug, late.pk, send={"starts_at": at(event, "11:00"), "minutes": "10", "place": STAGE})


def test_the_rest_at_the_end_another_place_and_none_at_all(first_round, teams, team_of, organiser, page_of):
    slug = first_round.event.slug
    give(first_round)
    team_of(first_round.event, "Imran Khan", "Damson")
    assert "1 team more, until 10:40 AM." in page_of(organiser, "event_times_rest", slug, send={})
    page = page_of(organiser, "event_times_place", slug, query=f"?place={STAGE}", send={"place": f"  {HALL} "})
    assert "4 teams are on in Seminar Hall 2 now." in page and STAGE not in words(page).split("Running late?")[1]
    assert page_of(organiser, "event_times_place", slug, query=f"?place={STAGE}") == 404
    assert "No team has a time any more." in page_of(organiser, "event_times_clear", slug, send={})
    assert not TeamTime.objects.exists()


def test_what_has_to_come_first(pitching, organiser, page_of):
    page = page_of(organiser, "event_times", pitching.slug)
    assert "First the teams" in page and "Give every team a time" not in page
    pitching.rounds.all().delete()
    assert "First a round" in page_of(organiser, "event_times", pitching.slug)
    assert "First a round" in page_of(organiser, "event_times_give", pitching.slug)
    assert "They come after the first round is made." in page_of(organiser, "event_home", pitching.slug)


def test_each_round_has_times_of_its_own(first_round, teams, organiser, page_of):
    final = first_round.event.rounds.create(name="Final", position=2)
    give(first_round), give(final, after=60, places=[HALL])
    page = page_of(organiser, "event_times", first_round.event.slug, query=f"?round={final.pk}")
    assert turns(page)[0].startswith("11:00 AM Apple") and HALL in page and STAGE not in page
    page = page_of(organiser, "event_times_clear", first_round.event.slug, query=f"?round={final.pk}", send={})
    assert times_in(first_round.event, first_round).count() == 3 and not times_in(first_round.event, final).exists()


# --- Who may do what -------------------------------------------------------------------------------


def test_who_may_open_the_times(first_round, teams, judge_of, organiser, admin_user, make_person, page_of):
    event = first_round.event
    give(first_round)
    volunteer, judge = make_person(full_name="Vikram Volunteer"), judge_of(first_round, *teams).person
    give_job(event, volunteer, Job.VOLUNTEER)
    student = teams[0].members.get().registration.person
    pages = [("event_times", ()), ("event_times_give", ()), ("event_team_time", (teams[0].pk,)), ("event_order", ())]
    may = {person.full_name: [page_of(person, name, event.slug, *more) not in (403, 404) for name, more in pages]
           for person in (admin_user, organiser, volunteer, judge, student, make_person(full_name="Someone Else"))}
    assert may == {"Admin Example": [True] * 4, "Organiser One": [True] * 4, "Vikram Volunteer": [False, False, False, True],
                   "Meera Iyer": [False] * 4, "Asha Rao": [False] * 4, "Someone Else": [False] * 4}
    change_job(event.jobs.get(person=organiser), switches={"edit_teams": False})
    page = page_of(organiser, "event_times", event.slug)
    assert turns(page)[0] == "10:00 AM Apple Meera Iyer" and "Running late?" not in page and "Change the place" not in page
    for name in ("event_times_give", "event_times_rest", "event_times_move", "event_times_clear"):
        assert page_of(organiser, name, event.slug, send={}) == 403
    assert TeamTime.objects.count() == 3


def test_an_event_without_times_has_none_of_the_pages(make_event, organiser, team_of, page_of):
    event = make_event(kind="ideathon", teams=(1, 3))
    give_job(event, organiser, Job.ORGANISER)
    team = team_of(event, "Asha Rao", "Apple")[0]
    for name, more in (("event_times", ()), ("event_times_give", ()), ("event_team_time", (team.pk,)), ("event_order", ())):
        assert page_of(organiser, name, event.slug, *more) == 404


def test_a_team_of_another_event_has_no_time_here(first_round, teams, make_event, team_of, organiser, page_of):
    other = team_of(make_event(kind="pitching", teams=(1, 3)), "Imran Khan", "Elsewhere")[0]
    assert page_of(organiser, "event_team_time", first_round.event.slug, other.pk) == 404


# --- Everyone else ---------------------------------------------------------------------------------


def test_the_printed_list_names_the_judges_only_for_organisers(first_round, teams, judge_of, organiser, make_person, page_of):
    event = first_round.event
    give(first_round)
    judge_of(first_round, *teams)
    volunteer = make_person(full_name="Vikram Volunteer")
    give_job(event, volunteer, Job.VOLUNTEER)
    assert "Meera Iyer" in page_of(organiser, "event_order", event.slug)
    page = page_of(volunteer, "event_order", event.slug)
    assert "Meera Iyer" not in page and "Judges" not in words(page).split("Print", 1)[1]
    assert "10:00 AM Apple Asha Rao 10:10 AM Banana Ravi Kumar 10:20 AM Cherry Neha Joshi" in words(page)
    assert reverse("event_order", args=[event.slug]) in page_of(volunteer, "who_came", event.slug)


def test_a_volunteer_with_rooms_sees_the_teams_there(first_round, teams, rooms, make_person, page_of):
    event = first_round.event
    give(first_round, places=[])
    assert the_times(first_round) == ["10:00 Apple, L501", "10:00 Banana, L502", "10:10 Cherry, L501"]
    volunteer = make_person(full_name="Vikram Volunteer")
    give_job(event, volunteer, Job.VOLUNTEER)[0].rooms.add(rooms[0])
    page = page_of(volunteer, "event_order", event.slug)
    assert "Apple" in page and "Cherry" in page and "Banana" not in page and "L502" not in page


def test_a_team_sees_its_own_time(first_round, teams, page_of):
    event, person = first_round.event, teams[2].members.get().registration.person
    page = page_of(person, "own_team", event.slug)
    assert "Your team is on" not in page
    give(first_round)
    page = words(page_of(person, "own_team", event.slug))
    assert "Your team is on at 10:20 AM" in page and f"{STAGE} (First pitch). 2 teams go before you." in page
    assert "Apple" not in page
    assert f"Your team is on at 10:20 AM , {STAGE}" in words(page_of(person, "my_events")).replace("10:20 AM,", "10:20 AM ,")
    first = words(page_of(teams[0].members.get().registration.person, "own_team", event.slug))
    assert "Nobody goes before you." in first


def test_my_events_says_the_day_when_it_is_not_the_first_one(first_round, teams, page_of):
    event, person = first_round.event, teams[0].members.get().registration.person
    event.ends_at += timedelta(days=1)
    event.save()
    give(first_round, after=25 * 60)
    day = timezone.localtime(event.ends_at)
    assert f"Your team is on <strong>{day:%a} {day.day} {day:%b} at 11:00 AM</strong>, {STAGE}" in page_of(person, "my_events")


def test_on_the_day_it_says_now_and_then_nothing(first_round, teams, page_of):
    event, person = first_round.event, teams[0].members.get().registration.person
    now = timezone.now()
    event.starts_at, event.ends_at = now - timedelta(minutes=2), now + timedelta(hours=2)
    event.save()
    give(first_round)
    assert "Your team is on now" in words(page_of(person, "own_team", event.slug))
    assert "Your team is on now" in words(page_of(person, "my_events"))
    TeamTime.objects.update(starts_at=now - timedelta(hours=1))
    page = page_of(person, "own_team", event.slug)
    assert "Your team is on" not in page and "Your team was on:" in page
    assert "Your team is on" not in page_of(person, "my_events")


def test_a_judge_sees_the_teams_in_the_order_they_are_on(first_round, teams, judge_of, page_of):
    event, judge = first_round.event, judge_of(first_round, *teams)
    apple, _, cherry = give(first_round)
    services.swap(apple, cherry)
    page = page_of(judge.person, "hackathon_judge_event", event.slug)
    assert [name for _, name in sorted((page.index(name), name) for name in ("Apple", "Banana", "Cherry"))] == ["Cherry", "Banana", "Apple"]
    assert "10:20 AM" in page
    assert "Cherry is on" in page_of(judge.person, "my_events")
    sheet = Assignment.objects.get(faculty=judge, team=teams[0])
    assert "10:20 AM, Open Air Theatre" in page_of(judge.person, "hackathon_mark", sheet.pk)


def test_the_page_of_a_team_tells_the_organisers_too(first_round, teams, organiser, page_of):
    give(first_round)
    page = page_of(organiser, "event_team", first_round.event.slug, teams[1].pk)
    assert "10:10 AM, Open Air Theatre" in page and reverse("event_times", args=[first_round.event.slug]) in page
