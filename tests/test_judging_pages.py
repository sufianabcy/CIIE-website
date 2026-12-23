"""Judging at an ideathon or a pitching day: the rounds, each with a mark sheet, and which judge marks which team. (A hackathon
has pages of its own for this, see test_rubric.py, test_bulk.py and test_faculty_flow.py.)"""

import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db.models import Min
from django.urls import reverse
from django.utils import timezone

from access.models import EventJob
from access.services import change_job, give_job
from events.models import Event
from hackathon import judging, rubric
from hackathon.models import Assignment, Criterion, Round, Team, TeamMember
from hackathon.services import hide_marks, save_ratings, show_marks
from registrations.services import register

pytestmark = pytest.mark.django_db
Job = EventJob.Job


@pytest.fixture
def ideathon(make_event, organiser):
    event = make_event(kind="ideathon", title="Idea Sprint")
    give_job(event, organiser, Job.ORGANISER)
    return event


@pytest.fixture
def judge_at(make_person):
    """A new judge: judge_at(event, "Prof. Asha")."""
    return lambda event, name="Prof. One": give_job(event, make_person(full_name=name), Job.JUDGE)[0]


@pytest.fixture
def boss(client, admin_user):
    client.force_login(admin_user)
    return admin_user


def make_teams(event, *names) -> list[Team]:
    return [Team.objects.create(event=event, name=name) for name in names]


def make_round(event, name="Final", *lines, **details) -> Round:
    """An open round with a mark sheet: make_round(event, "Final", ("Idea", 10))."""
    now = timezone.now()
    times = {"opens_at": now - timedelta(hours=1), "closes_at": now + timedelta(hours=1)}
    round_ = Round.objects.create(event=event, name=name, position=event.rounds.count() + 1, **{**times, **details})
    for position, (label, marks) in enumerate(lines or [("Idea", 10)], start=1):
        Criterion.objects.create(round=round_, label=label, max_marks=marks, position=position)
    rubric.set_total(round_)
    return round_


def give(judge, round_, *teams) -> list[Assignment]:
    return [Assignment.objects.create(round=round_, faculty=judge, team=team) for team in teams]


def give_marks(assignment, stars=4, submit=True) -> None:
    save_ratings(assignment, dict.fromkeys(assignment.round.criteria.all(), stars), "", submit=submit)


def address(name, event, *args) -> str:
    return reverse(f"hackathon_{name}", args=[event.slug, *args])


def page_of(client, name, event, *args) -> str:
    answer = client.get(address(name, event, *args))
    assert answer.status_code == 200, (name, answer.status_code)
    return answer.content.decode()


def words(html) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def sheet(*lines, old=(), **boxes) -> dict:
    """What the page of a round sends. lines: (what they look at, out of). old: the saved lines among them, that come first."""
    data = {"name": "Final", "line-TOTAL_FORMS": len(lines), "line-INITIAL_FORMS": len(old), "line-MIN_NUM_FORMS": 0, "line-MAX_NUM_FORMS": 1000}
    for number, (label, marks) in enumerate(lines):
        data |= {f"line-{number}-label": label, f"line-{number}-max_marks": marks}
    for number, line in enumerate(old):
        data[f"line-{number}-id"] = line.pk
    return data | boxes


def lines_of(round_) -> list[tuple[str, int]]:
    return [(line.label, int(line.max_marks)) for line in round_.criteria.all()]


# --- Rounds and their mark sheets ---------------------------------------------------------------------


def test_the_first_round_with_its_mark_sheet(client, ideathon, boss):
    assert "No round yet" in page_of(client, "manage_rounds", ideathon)
    page = page_of(client, "manage_round_add", ideathon)
    assert 'value="Round 1"' in page and page.count("data-line>") == 4  # three empty lines, and the one that "Add a line" copies
    client.post(address("manage_round_add", ideathon), sheet(("Idea", 10), ("Pitch", 15), ("", 10)))
    round_ = ideathon.rounds.get()
    assert lines_of(round_) == [("Idea", 10), ("Pitch", 15)] and round_.total_marks == 25  # nobody types what they add up to
    page = page_of(client, "manage_rounds", ideathon)
    assert "Idea 10 Pitch 15 Together 25" in words(page) and "No time yet" in page
    assert not {"rubric", "criteria", "criterion", "faculty"} & set(words(page).lower().split())


def test_a_mark_sheet_keeps_its_order(client, ideathon, boss):
    """New lines come last, and a line can be taken away."""
    round_ = make_round(ideathon, "Final", ("Idea", 10), ("Team", 10))
    idea, team = round_.criteria.all()
    client.post(address("manage_round_edit", ideathon, round_.pk),
                sheet(("Idea", 20), ("Team", 10), ("Pitch", 5), ("Slides", 5), old=[idea, team], **{"line-1-DELETE": "on"}))
    round_.refresh_from_db()
    assert lines_of(round_) == [("Idea", 20), ("Pitch", 5), ("Slides", 5)] and round_.total_marks == 30


def test_a_round_that_is_filled_in_wrongly_says_so_and_keeps_what_was_typed(client, ideathon, boss):
    now = timezone.localtime().replace(second=0, microsecond=0)
    box = "%Y-%m-%dT%H:%M"
    answer = client.post(address("manage_round_add", ideathon), sheet(
        ("Idea", 0), opens_at=now.strftime(box), closes_at=(now - timedelta(hours=1)).strftime(box)))
    page = answer.content.decode()
    assert answer.status_code == 200 and not ideathon.rounds.exists()
    assert "The round has to close after it opens." in page and 'value="Idea"' in page


def test_pressing_save_twice_makes_one_round(client, ideathon, boss, monkeypatch):
    add, all_rounds = address("manage_round_add", ideathon), address("manage_rounds", ideathon)
    assert client.post(add, sheet(("Idea", 10)))["Location"] == all_rounds
    assert "There is a round with this name already." in client.post(add, sheet(("Idea", 10), name="final")).content.decode()
    assert ideathon.rounds.count() == 1
    # In the very same moment: neither has seen the other one, and the database keeps the second out.
    monkeypatch.setattr("hackathon.judging_forms.RoundForm.clean_name", lambda form: form.cleaned_data["name"])
    monkeypatch.setattr("hackathon.judging_views.Max", lambda place: Min(place) - 1)
    assert client.post(add, sheet(("Idea", 10)))["Location"] == all_rounds
    assert ideathon.rounds.count() == 1 and "This round is saved already." in page_of(client, "manage_rounds", ideathon)


def test_an_organiser_says_when_and_an_admin_makes_the_mark_sheet(client, ideathon, organiser):
    round_ = make_round(ideathon)
    client.force_login(organiser)
    page = page_of(client, "manage_round_edit", ideathon, round_.pk)
    assert "An admin makes the mark sheet" in page and "Idea: 10 marks" in page and "data-line" not in page
    client.post(address("manage_round_edit", ideathon, round_.pk), sheet(("Mine", 50), name="The final", focus="Mine"))  # what isn't theirs is left out
    round_.refresh_from_db()
    assert (round_.name, round_.focus, lines_of(round_)) == ("The final", "", [("Idea", 10)])
    change_job(ideathon.jobs.organisers().get(), switches={"manage_fields": True})
    client.post(address("manage_round_edit", ideathon, round_.pk), sheet(("Mine", 50)))
    assert ("Mine", 50) in lines_of(round_)
    change_job(ideathon.jobs.organisers().get(), switches={"edit_rounds": False})
    assert client.get(address("manage_round_edit", ideathon, round_.pk)).status_code == 403


def test_a_mark_sheet_with_marks_on_it_is_locked(client, ideathon, boss, judge_at):
    round_, line = make_round(ideathon), None
    give_marks(*give(judge_at(ideathon), round_, *make_teams(ideathon, "Rocket")))
    line, edit = round_.criteria.get(), address("manage_round_edit", ideathon, round_.pk)
    page = page_of(client, "manage_round_edit", ideathon, round_.pk)
    assert "The judges have given marks on it" in page and "data-line" not in page and "Delete this round" not in page
    client.post(edit, sheet(("Other", 50), old=[line], name="The final"))
    round_.refresh_from_db()
    assert (round_.name, lines_of(round_)) == ("The final", [("Idea", 10)])  # the name isn't part of the sheet
    client.post(edit, {"action": "unlock"})
    client.post(edit, sheet(("The idea", 20), old=[line]))
    assert lines_of(round_) == [("The idea", 20)]


def test_only_an_admin_unlocks_a_mark_sheet(client, ideathon, organiser, judge_at):
    round_ = make_round(ideathon)
    give_marks(*give(judge_at(ideathon), round_, *make_teams(ideathon, "Rocket")))
    change_job(ideathon.jobs.organisers().get(), switches={"manage_fields": True})
    client.force_login(organiser)
    assert "Change the mark sheet anyway" not in page_of(client, "manage_round_edit", ideathon, round_.pk)
    assert client.post(address("manage_round_edit", ideathon, round_.pk), {"action": "unlock"}).status_code == 403


def test_an_event_without_more_rounds_has_one(client, make_event, boss):
    event = make_event(kind="session", title="Quiz", blocks=["names", "teams", "judges"])
    client.post(address("manage_round_add", event), sheet(("Answers", 10)))
    assert event.rounds.count() == 1 and "Add a round" not in page_of(client, "manage_rounds", event)
    assert client.get(address("manage_round_add", event)).status_code == 404


def test_the_rounds_of_another_event_can_be_used_again(client, make_event, ideathon, boss, organiser, make_person):
    old = make_event(kind="pitching", title="Pitch to win")
    make_round(old, "Final", ("Pitch", 30))
    draft = make_event(kind="pitching", title="Secret draft", status=Event.Status.DRAFT)
    make_round(draft, "Final", ("Secret", 30))
    assert "Pitch to win" in page_of(client, "manage_rounds", ideathon) and "Secret draft" in page_of(client, "manage_rounds", ideathon)  # an admin

    change_job(ideathon.jobs.organisers().get(), switches={"manage_fields": True})
    client.force_login(organiser)
    page, settings = page_of(client, "manage_rounds", ideathon), address("rubric_settings", ideathon)
    assert "Pitch to win" in page and "Secret draft" not in page
    assert client.post(settings, {"action": "copy", "source": draft.pk}).status_code == 404
    assert client.post(settings, {"action": "copy", "source": old.pk})["Location"] == address("manage_rounds", ideathon)
    assert lines_of(ideathon.rounds.get()) == [("Pitch", 30)]


def test_a_new_mark_sheet_asks_only_what_was_put_on_it(ideathon, make_event):
    """No remarks to write, no self-score and no recommendation, which every hackathon starts with."""
    assert rubric.prompts(make_round(ideathon)) == []
    settings = rubric.settings_for(ideathon)
    assert (settings.self_score_max, settings.recommendations, settings.eliminate_teams) == (None, [], True)
    hack = make_event(kind="hackathon", title="Hack")
    assert rubric.prompts(make_round(hack)) and rubric.settings_for(hack).recommendations


def test_open_and_close_a_round_and_show_its_marks(client, ideathon, boss, judge_at):
    round_ = make_round(ideathon, opens_at=None, closes_at=None)
    judge, team = judge_at(ideathon), make_teams(ideathon, "Rocket")[0]
    given, = give(judge, round_, team)
    act = lambda what: client.post(address("round_action", ideathon, round_.pk, what))  # noqa: E731
    assert act("open")["Location"] == address("manage_rounds", ideathon)  # and not the hackathon's Overview
    assert "Open now" in page_of(client, "manage_rounds", ideathon) and "0 of 1 mark sheets are in" in page_of(client, "manage_rounds", ideathon)
    give_marks(given)
    act("close"), act("publish")
    page = page_of(client, "manage_rounds", ideathon)
    assert "1 of 1 mark sheets are in" in page and "The teams see their marks." in page
    act("unpublish")
    assert "The teams don't see their marks." in page_of(client, "manage_rounds", ideathon)


def test_hidden_marks_stay_hidden_though_a_time_was_chosen(ideathon):
    """The marks came by themselves at that time. Taking them back takes the time away too, or they would be back at once."""
    past, later = timezone.now() - timedelta(hours=1), timezone.now() + timedelta(days=1)
    round_ = make_round(ideathon, release_marks_at=past)
    assert round_.marks_released()
    hide_marks(round_)
    assert not Round.objects.get().marks_released() and Round.objects.get().release_marks_at is None
    round_.release_marks_at = later
    show_marks(round_)
    hide_marks(round_)
    assert Round.objects.get().release_marks_at == later  # a time that is still to come stays


# --- Who marks which team -----------------------------------------------------------------------------


def test_what_is_missing_first(client, ideathon, boss, judge_at):
    says = lambda: words(page_of(client, "manage_allocations", ideathon))  # noqa: E731
    assert "First the teams" in says()
    make_teams(ideathon, "Rocket", "Comet")
    assert "First the judges" in says()
    judge_at(ideathon)
    assert "First a round" in says()
    make_round(ideathon)
    assert "2 of 2 teams have no judge in Final: Comet, Rocket." in says() and "No teams yet" in says()


def test_sharing_out_is_fair(ideathon, judge_at):
    judges, teams = [judge_at(ideathon, f"Prof. {n}") for n in range(4)], make_teams(ideathon, *(f"Team {n}" for n in range(10)))
    first, final = make_round(ideathon, "First look"), make_round(ideathon, "Final")
    given, short = judging.share_out(ideathon, [first, final], 2)
    assert (given, short) == (40, [])
    for round_ in (first, final):
        assert {team.assignments.filter(round=round_).count() for team in teams} == {2}
        assert {judge.assignments.filter(round=round_).count() for judge in judges} == {5}
    for team in teams:  # whoever saw the team in the first round sees it again
        assert set(team.assignments.filter(round=first).values_list("faculty")) == set(team.assignments.filter(round=final).values_list("faculty"))
    assert judging.share_out(ideathon, [first, final], 2) == (0, [])  # what is there stays


def test_nobody_gets_a_team_they_guide_or_are_in(make_event, judge_at):
    event = make_event(kind="session", title="Quiz", blocks=["names", "teams", "judges", "mentors"])
    guide, member = judge_at(event, "Prof. Guide"), judge_at(event, "Prof. Member")
    guided, joined, free = make_teams(event, "Guided", "Joined", "Free")
    Team.objects.filter(pk=guided.pk).update(mentor=guide.person)
    TeamMember.objects.create(team=joined, registration=register(event=event, person=member.person)[0])
    round_ = make_round(event)
    given, short = judging.share_out(event, [round_], 2)
    assert (given, short) == (4, [guided, joined])  # each of these two has only one judge who may mark it
    theirs = lambda judge: set(judge.assignments.values_list("team__name", flat=True))  # noqa: E731
    assert theirs(guide) == {"Joined", "Free"} and theirs(member) == {"Guided", "Free"}
    assert judging.set_teams(guide, round_, [guided, free]) == [] and theirs(guide) == {"Free"}  # nor by hand


def test_a_judge_who_is_switched_off_gets_no_teams(client, ideathon, boss, judge_at):
    on, off = judge_at(ideathon, "Prof. On"), judge_at(ideathon, "Prof. Off")
    change_job(off, is_active=False)
    teams, round_ = make_teams(ideathon, "Rocket", "Comet"), make_round(ideathon)
    page = client.post(address("manage_allocations", ideathon), {"per_team": 1}, follow=True).content.decode()
    assert on.assignments.count() == 2 and not off.assignments.exists()
    assert "Every team has a judge in Final." in page and "Every judge has about as many teams." in page
    assert client.get(address("judge_teams", ideathon, off.pk)).status_code == 404
    # A team that only someone who is switched off marks counts as one without a judge.
    Assignment.objects.all().delete()
    give(off, round_, *teams)
    assert "2 of 2 teams have no judge" in page_of(client, "manage_allocations", ideathon)


def test_the_teams_of_one_judge(client, ideathon, boss, judge_at):
    asha, ravi = judge_at(ideathon, "Prof. Asha"), judge_at(ideathon, "Prof. Ravi")
    rocket, comet, orbit = make_teams(ideathon, "Rocket", "Comet", "Orbit")
    first, final = make_round(ideathon, "First look"), make_round(ideathon, "Final")
    give(ravi, first, rocket)
    page_address = address("judge_teams", ideathon, asha.pk)
    page = client.get(f"{page_address}?round={first.pk}").content.decode()
    assert "The teams of Prof. Asha" in page and "Also: Prof. Ravi" in page
    client.post(f"{page_address}?round={first.pk}", {"teams": [rocket.pk, comet.pk], "every_round": "1"})
    theirs = lambda round_: sorted(asha.assignments.filter(round=round_).values_list("team__name", flat=True))  # noqa: E731
    assert theirs(first) == theirs(final) == ["Comet", "Rocket"]
    client.post(f"{page_address}?round={final.pk}", {"teams": [orbit.pk]})
    assert theirs(first) == ["Comet", "Rocket"] and theirs(final) == ["Orbit"]
    listed = words(client.get(f"{address('manage_allocations', ideathon)}?round={final.pk}").content.decode())
    assert "1 team: Orbit" in listed and "2 of 3 teams have no judge in Final: Comet, Rocket." in listed


def test_a_team_with_marks_stays_with_its_judge(client, ideathon, boss, organiser, judge_at):
    judge, (rocket, comet), round_ = judge_at(ideathon), make_teams(ideathon, "Rocket", "Comet"), make_round(ideathon)
    marked, _ = give(judge, round_, rocket, comet)
    give_marks(marked, submit=False)
    page_address = address("judge_teams", ideathon, judge.pk)
    client.post(page_address, {"teams": []})
    assert [a.team for a in judge.assignments.all()] == [rocket] and marked.scores.exists()
    assert judging.set_teams(judge, round_, [comet]) == [rocket]  # whatever page asks for it

    take_away = address("manage_allocation_delete", ideathon, marked.pk)
    assert take_away in client.get(page_address).content.decode()
    client.force_login(organiser)  # who may not change marks
    assert take_away not in client.get(page_address).content.decode()
    client.post(take_away)
    assert judge.assignments.filter(team=rocket).exists()
    client.force_login(boss)
    client.post(take_away)
    assert not judge.assignments.filter(team=rocket).exists()


def test_who_may_choose_the_teams(client, ideathon, organiser, judge_at, make_person):
    judge, team, round_ = judge_at(ideathon), make_teams(ideathon, "Rocket")[0], make_round(ideathon)
    pages = [address("manage_allocations", ideathon), address("judge_teams", ideathon, judge.pk)]
    for person in (judge.person, make_person()):
        client.force_login(person)
        assert [client.get(page).status_code for page in pages] == [403, 403]
    change_job(ideathon.jobs.organisers().get(), switches={"edit_allocations": False})
    client.force_login(organiser)
    page = client.get(pages[0]).content.decode()
    assert "Share the teams out" not in page and "Choose teams" not in page and "Prof. One" in page
    assert client.post(pages[0], {"per_team": 1}).status_code == 403 and client.get(pages[1]).status_code == 403
    change_job(ideathon.jobs.organisers().get(), switches={"edit_allocations": True})
    client.post(pages[1], {"teams": [team.pk]})
    assert round_.assignments.get().faculty == judge


# --- What the others see ------------------------------------------------------------------------------


def test_a_judge_marks_their_teams(client, ideathon, judge_at):
    judge, (rocket, comet), round_ = judge_at(ideathon), make_teams(ideathon, "Rocket", "Comet"), make_round(ideathon, "Final", ("Idea", 10), ("Pitch", 20))
    mine, = give(judge, round_, rocket)
    theirs, = give(judge_at(ideathon, "Prof. Two"), round_, comet)
    client.force_login(judge.person)
    page = page_of(client, "judge_event", ideathon)
    assert "Rocket" in page and "Comet" not in page and "Room" not in page
    sheet_address = reverse("hackathon_mark", args=[mine.pk])
    page = client.get(sheet_address).content.decode()
    assert "Idea" in page and "Pitch" in page and "Room" not in page and "rubric" not in page.lower()
    assert client.get(reverse("hackathon_mark", args=[theirs.pk])).status_code in (403, 404)
    save_ratings(mine, {line: 4 for line in round_.criteria.all()}, "", submit=True)
    assert rubric.team_score(round_, rocket)["total"] == Decimal(24)


def test_a_team_sees_its_marks_when_they_are_shown(client, ideathon, judge_at, make_person):
    student, (team,), round_ = make_person(full_name="Asha Rao"), make_teams(ideathon, "Rocket"), make_round(ideathon)
    TeamMember.objects.create(team=team, registration=register(event=ideathon, person=student)[0], is_leader=True)
    judge = judge_at(ideathon, "Prof. Secret")
    give_marks(*give(judge, round_, team))
    client.force_login(student)
    my_team = lambda: client.get(reverse("my_hackathon", args=[ideathon.slug])).content.decode()  # noqa: E731
    page = my_team()
    assert "<title>My team" in page and "My hackathon" not in page and "Room" not in page and "Mentor" not in page
    assert "The judges have marked your team." in page and "round-marks" not in page and "Prof. Secret" not in page
    show_marks(round_)
    page = my_team()
    assert "Idea 8 / 10 Together 8 / 10" in words(page) and "Prof. Secret" not in page


def test_a_judge_is_told_when_a_round_has_no_time_yet(client, ideathon, judge_at):
    judge, team = judge_at(ideathon), make_teams(ideathon, "Rocket")
    later = make_round(ideathon, "Final", opens_at=None, closes_at=None)
    over = make_round(ideathon, "First look", closes_at=timezone.now() - timedelta(minutes=1))
    sheets = give(judge, later, *team) + give(judge, over, *team)
    client.force_login(judge.person)
    teams = words(client.get(reverse("hackathon_judge_event", args=[ideathon.slug])).content.decode())
    assert "Final No time yet" in teams and "First look Marking closed" in teams
    said = [client.get(reverse("hackathon_mark", args=[sheet.pk])).content.decode() for sheet in sheets]
    assert "Final has no time yet." in said[0] and "Marking for First look is closed." in said[1]


def test_bands_show_once_an_admin_has_chosen_them(client, ideathon, make_event, judge_at):
    """A hackathon has them from the start."""
    hack = make_event(kind="hackathon", title="Hack")

    def sheet_of(event):
        judge = judge_at(event)
        client.force_login(judge.person)
        return client.get(reverse("hackathon_mark", args=[give(judge, make_round(event), *make_teams(event, "Rocket"))[0].pk])).content.decode()

    assert "marksheet-bands" in sheet_of(hack) and "marksheet-bands" not in sheet_of(ideathon)
    settings = rubric.settings_for(ideathon)
    settings.bands = [{"name": "Wow", "min": 50}, {"name": "Keep going", "min": 0}]
    settings.save()
    page = client.get(reverse("hackathon_mark", args=[Assignment.objects.get(round__event=ideathon).pk])).content.decode()
    assert "marksheet-bands" in page and "Wow" in page


# --- The marks, and who goes on -------------------------------------------------------------------------


@pytest.fixture
def two_rounds(ideathon, judge_at):
    """A first round that two judges marked, and a final without a time: Lotus 9, Rocket 7, Comet 7, and Nova without marks."""
    asha, ravi = judge_at(ideathon, "Prof. Asha"), judge_at(ideathon, "Prof. Ravi")
    first = make_round(ideathon, "First look")
    make_round(ideathon, "Final", opens_at=None, closes_at=None)
    lotus, rocket, comet, nova = make_teams(ideathon, "Lotus", "Rocket", "Comet", "Nova")
    for judge, stars in ((asha, (4, 3, 3)), (ravi, (5, 4, 4))):
        for sheet, given in zip(give(judge, first, lotus, rocket, comet), stars):
            give_marks(sheet, given)
    give(ravi, first, nova)
    return ideathon


def order(client, event, **query) -> list[tuple]:
    """[(place, team, marks)], as the marks page has them."""
    rows = client.get(address("marks", event), query).context["rows"]
    return [(row.place, row.team.name, row.score and int(row.score["total"])) for row in rows]


def test_the_marks_have_the_best_team_first(client, two_rounds, boss):
    assert order(client, two_rounds) == [(1, "Lotus", 9), (2, "Comet", 7), (2, "Rocket", 7), (0, "Nova", None)]
    page = page_of(client, "marks", two_rounds)
    said = words(page)
    assert "1 mark sheet is not in yet" in said and "Still missing: Prof. Ravi" in said
    assert "Marks Prof. Asha Prof. Ravi Idea / 10 8 10 Together 8 10" in said  # what each judge gave
    assert "Choose who goes on to Final" in said and not {"rubric", "criterion", "faculty"} & set(said.lower().split())
    assert order(client, two_rounds, round=two_rounds.rounds.last().pk) == [(0, name, None) for name in ("Comet", "Lotus", "Nova", "Rocket")]


def test_marks_that_are_not_handed_in_dont_count(client, two_rounds, boss):
    give_marks(Assignment.objects.get(team__name="Nova"), 5, submit=False)
    assert order(client, two_rounds)[-1] == (0, "Nova", None)
    assert "Together 10 missing" in words(page_of(client, "marks", two_rounds))


def test_the_marks_page_before_there_are_any(client, ideathon, boss):
    assert "This event has no round yet" in page_of(client, "marks", ideathon)
    make_round(ideathon)
    assert "There is no team in Final." in page_of(client, "marks", ideathon)


def test_an_admin_chooses_who_goes_on(client, two_rounds, boss, make_person):
    first, final = two_rounds.rounds.all()
    people = {}
    for team in two_rounds.teams.all():
        people[team.name] = make_person()
        TeamMember.objects.create(team=team, registration=register(event=two_rounds, person=people[team.name])[0], is_leader=True)
    judging.share_out(two_rounds, [final], 1)
    page = client.get(address("advance", two_rounds, first.pk))
    assert [row.ticked for row in page.context["rows"]] == [False] * 4  # nobody goes on by themselves
    assert "Tick the teams that go on first." in client.post(address("advance", two_rounds, first.pk)).content.decode()
    assert not first.outcomes.exists()

    going_on = [team.pk for team in two_rounds.teams.filter(name__in=("Lotus", "Comet"))]
    answer = client.post(address("advance", two_rounds, first.pk), {"advance": going_on}, follow=True)
    said = words(answer.content.decode())
    assert "2 of 4 teams go on to Final." in said and "2 of 4 teams go on." in said and "Change who goes on" in said
    assert set(first.outcomes.filter(advanced=True).values_list("team", flat=True)) == set(going_on)
    # From here on the final is only about these two teams.
    assert [name for _, name, _ in order(client, two_rounds, round=final.pk)] == ["Comet", "Lotus"]
    assert "2 teams go on" not in words(client.get(address("manage_allocations", two_rounds), {"round": final.pk}).content.decode())
    shown = client.get(address("manage_allocations", two_rounds), {"round": final.pk}).context["rows"]
    assert {sheet.team.name for _, sheets, _ in shown for sheet in sheets} == {"Lotus", "Comet"}
    row = next(one for one in client.get(address("manage_rounds", two_rounds)).context["rounds"] if one == final)
    assert (row.sheets, row.handed_in) == (2, 0)

    mine = {}
    for name, person in people.items():
        client.force_login(person)
        mine[name] = words(client.get(reverse("my_hackathon", args=[two_rounds.slug])).content.decode())
    assert "Your team goes on to Final." in mine["Lotus"] and "Final Time to be announced" in mine["Lotus"]
    assert "Your team doesn't go on." in mine["Rocket"] and "Final" not in mine["Rocket"]


def test_a_round_with_a_rule_has_the_teams_that_meet_it_ticked(client, two_rounds, boss):
    first = two_rounds.rounds.first()
    first.min_total = 8
    first.save()
    rows = client.get(address("advance", two_rounds, first.pk)).context["rows"]
    assert [(row.team.name, row.ticked) for row in rows] == [("Lotus", True), ("Comet", False), ("Rocket", False), ("Nova", False)]


def test_who_goes_on_is_for_admins_and_needs_a_next_round(client, two_rounds, boss, organiser, make_event):
    first, final = two_rounds.rounds.all()
    assert client.get(address("advance", two_rounds, final.pk)).status_code == 404  # nothing comes after it
    settings = rubric.settings_for(two_rounds)
    settings.eliminate_teams = False
    settings.save()
    assert client.get(address("advance", two_rounds, first.pk)).status_code == 404  # every team is in every round
    client.force_login(organiser)
    assert client.get(address("advance", two_rounds, first.pk)).status_code == 403


def test_what_goes_for_all_the_mark_sheets(client, ideathon, make_event, boss, judge_at):
    page = page_of(client, "rubric_settings", ideathon)
    assert "A note for the judges" in page and "Only some teams go on" in page and "Scoring bands" not in page
    answer = client.post(address("rubric_settings", ideathon), {"guidance": "Be kind."})
    assert answer["Location"] == address("manage_rounds", ideathon)
    settings = rubric.settings_for(ideathon)
    settings.refresh_from_db()
    assert (settings.guidance, settings.eliminate_teams) == ("Be kind.", False)
    assert "Scoring bands" in client.get(address("rubric_settings", ideathon), {"all": 1}).content.decode()
    one_round = make_event(kind="pitching", blocks=["teams", "names", "judges"])
    assert "Only some teams go on" not in page_of(client, "rubric_settings", one_round)
    assert "Scoring bands" in page_of(client, "rubric_settings", make_event(kind="hackathon"))


def test_an_event_without_judges_has_no_such_pages(client, make_event, boss):
    event = make_event(kind="session", title="Git in two hours")
    for name in ("manage_rounds", "manage_round_add", "manage_allocations"):
        assert client.get(address(name, event)).status_code == 404, name


def test_a_hackathon_keeps_its_own_pages(client, make_event, boss, judge_at):
    hack = make_event(kind="hackathon", title="Hack")
    judge = judge_at(hack)
    make_teams(hack, "Rocket")
    make_round(hack)
    assert "rubric" in page_of(client, "manage_rounds", hack).lower()
    assert "hackathon/who_marks.html" not in [template.name for template in client.get(address("manage_allocations", hack)).templates]
    assert client.get(address("judge_teams", hack, judge.pk)).status_code == 404  # there, a judge gets the teams of one room
    assert client.post(address("round_action", hack, hack.rounds.get().pk, "close"))["Location"] == address("dashboard", hack)
