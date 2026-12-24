"""The pages where organisers look after the teams of an event that isn't a hackathon: all of them, a new one, one with its
people, and the rooms. All names, IDs and emails here are made up."""

import re

import pytest
from django.urls import reverse

from access.models import EventJob
from access.services import change_job, give_job
from hackathon.models import Assignment, Round
from teams import ideas
from teams.models import Problem, Room, Team
from teams.selectors import not_in_a_team
from teams.services import join, leave
from tests.excel import rows_of

Job = EventJob.Job


@pytest.fixture
def ideathon(make_event, organiser):
    event = make_event(kind="ideathon", title="Idea Sprint", kl_only=False, teams=(2, 3))
    give_job(event, organiser, Job.ORGANISER)
    return event


@pytest.fixture
def judge_of(make_person):
    """A judge who marks these teams in this round."""

    def make(round_, *teams, name="Meera Iyer"):
        row, _ = give_job(round_.event, make_person(full_name=name), Job.JUDGE)
        for team in teams:
            Assignment.objects.create(round=round_, faculty=row, team=team)
        return row

    return make


def add_rooms(event):
    """Rooms are something that an admin can switch on at any event with teams."""
    event.blocks = [*event.blocks, "rooms"]
    event.save()


def rows(page, name) -> list[str]:
    """The words of each row of a list, without the buttons."""
    found, buttons = re.findall(rf'data-testid="{name}">(.*?)</li>', page, re.S), re.compile(r'<(button|a class="btn)\b.*?</(button|a)>', re.S)
    return [" ".join(re.sub(r"<[^>]+>", " ", buttons.sub("", row)).split()) for row in found]


def tabs(page) -> list[str]:
    return re.findall(r'href="\?(?:show=\w+)?"[^>]*>([^<]+)</a>', page)


# --- Every team ----------------------------------------------------------------------------------


def test_every_team_with_what_it_still_lacks(ideathon, organiser, team_of, page_of):
    page = page_of(organiser, "event_teams", ideathon.slug)
    assert "No teams yet" in page and "Make a team" in page
    rockets, asha = team_of(ideathon, "Asha Rao", "Rockets")
    owls, ravi = team_of(ideathon, "Ravi Kumar", "Owls")
    join(team_of(ideathon, "Neha Joshi", "Left behind")[1], rockets)
    Team.objects.filter(name="Left behind").update(number="7")
    ideas.save_problem(Problem(event=ideathon, title="Waste bins"))
    ideas.pick(asha, ideathon.problems.get())
    ideas.send_idea(asha, title="Sensors", words="", link="")
    page = page_of(organiser, "event_teams", ideathon.slug)
    assert "Teams (3)" in page and tabs(page) == ["All 3", "Too small 2", "No problem yet 2", "No idea yet 2"]
    assert rows(page, "team") == ["7. Left behind Nobody is in it Too small No problem yet No idea yet",
                                  "Owls Ravi Kumar Too small No problem yet No idea yet", "Rockets Asha Rao, Neha Joshi"]
    assert rows(page_of(organiser, "event_teams", ideathon.slug, query="?show=no_idea"), "team")[1:] == ["Owls Ravi Kumar Too small No problem yet No idea yet"]
    assert "No room" not in page and "Move to a room" not in page and "not in a team" not in page
    leave(ravi)
    assert "1 person is not in a team" in page_of(organiser, "event_teams", ideathon.slug)


def test_how_teams_work_is_on_the_same_page(ideathon, organiser, admin_user, team_of, page_of, judge_of):
    says = lambda: re.search(r'data-testid="rules">(.*?)</p>', page_of(organiser, "event_teams", ideathon.slug))[1]  # noqa: E731
    assert says() == "A team has 2 to 3 people. People make their own, and can change them until the judges know which ones they mark."
    judge_of(Round.objects.create(event=ideathon, name="Round 1"), team_of(ideathon, "Asha Rao", "Rockets")[0])
    assert says() == "A team has 2 to 3 people. People can't change their team any more, because the judges know which ones they mark."
    page = page_of(admin_user, "team_rules", ideathon.slug, send={"smallest": "1", "largest": "1"})
    assert "Teams (1)" in page and says() == "A team has 1 person. Only the organisers make and change teams."


def test_a_new_team_with_whoever_is_ticked(ideathon, organiser, team_of, place_of, page_of):
    team_of(ideathon, "Divya Nair", "Owls")
    assert "Everyone who has a place is in a team already." in page_of(organiser, "event_team_new", ideathon.slug)
    asha, ravi, neha, kiran = [place_of(ideathon, name).pk for name in ("Asha Rao", "Ravi Kumar", "Neha Joshi", "Kiran Das")]
    page = page_of(organiser, "event_team_new", ideathon.slug)
    assert "At most 3." in page and rows(page, "alone") == [f"{name} Somewhere College" for name in ("Asha Rao", "Kiran Das", "Neha Joshi", "Ravi Kumar")]
    page = page_of(organiser, "event_team_new", ideathon.slug, send={"name": "Rockets", "ids": [asha, ravi, neha, kiran]})
    assert "Teams here have at most 3 members, and you chose 4." in page and page.count(" checked") == 4 and 'value="Rockets"' in page
    page = page_of(organiser, "event_team_new", ideathon.slug, send={"name": "owls", "ids": [asha]})
    assert "Another team already has the name" in page and not ideathon.teams.filter(name="Rockets").exists()
    page = page_of(organiser, "event_team_new", ideathon.slug, send={"name": " Rockets ", "ids": [ravi, asha]})
    assert "Rockets is ready." in page and [row.split(" person")[0] for row in rows(page, "member")] == ["Asha Rao Leader", "Ravi Kumar"]
    assert "Later is ready." in page_of(organiser, "event_team_new", ideathon.slug, send={"name": "Later"})
    assert ideathon.teams.get(name="Later").members.count() == 0


# --- One team -------------------------------------------------------------------------------------


def test_people_come_and_go_and_lead(ideathon, organiser, team_of, place_of, page_of):
    rockets, asha = team_of(ideathon, "Asha Rao", "Rockets")
    others = [place_of(ideathon, name) for name in ("Ravi Kumar", "Neha Joshi", "Kiran Das")]
    at = "event_team_people", ideathon.slug, rockets.pk
    page = page_of(organiser, "event_team", ideathon.slug, rockets.pk)
    assert "It needs 1 more person." in page and page.count("<option") == 3
    page = page_of(organiser, *at, send={"action": "add", "chosen": others[0].pk})
    assert "Ravi Kumar is in Rockets now." in page and "It needs" not in page and page.count("<option") == 2
    page_of(organiser, *at, send={"action": "add", "chosen": others[1].pk})
    page = page_of(organiser, *at, send={"action": "add", "chosen": others[2].pk})  # from a page that was opened before
    assert "Rockets has 3 members; teams here have at most 3, so 1 more won&#x27;t fit." in page and "It is full" in page and "<option" not in page
    ravi = rockets.members.get(registration=others[0])
    page = page_of(organiser, *at, send={"action": "lead", "chosen": ravi.pk})
    assert "Ravi Kumar leads Rockets now." in page and rows(page, "member")[0].startswith("Ravi Kumar Leader")
    page = page_of(organiser, *at, send={"action": "remove", "chosen": ravi.pk})
    assert "Ravi Kumar is not in Rockets any more." in page and rockets.members.get(is_leader=True).registration == asha
    assert others[0] in not_in_a_team(ideathon)
    for action, chosen in (("remove", ravi.pk), ("lead", "x"), ("add", asha.pk), ("dance", asha.pk)):
        assert page_of(organiser, *at, send={"action": action, "chosen": chosen}) == 404


def test_an_organiser_writes_down_what_a_team_works_on(ideathon, organiser, team_of, page_of):
    rockets, asha = team_of(ideathon, "Asha Rao", "Rockets")
    owls, ravi = team_of(ideathon, "Ravi Kumar", "Owls")
    waste = ideas.save_problem(Problem(event=ideathon, title="Waste bins", most_teams=1))
    ideas.pick(ravi, waste)
    at = "event_team_work", ideathon.slug, rockets.pk
    assert "Nothing yet. They can pick a problem and send in their idea until" in page_of(organiser, "event_team", ideathon.slug, rockets.pk)
    assert "1. Waste bins" in page_of(organiser, *at)
    page = page_of(organiser, *at, send={"problem": waste.pk, "project_title": "Sensors", "project_description": "In each bin", "link": "", "category": "Cleaner"})
    assert "Waste bins" in page and "Sensors" in page and "Cleaner" in page and "Last changed by Organiser One" in page  # a full one, too
    rockets.refresh_from_db()
    assert (rockets.problem, rockets.project_title, rockets.category, rockets.idea_by) == (waste, "Sensors", "Cleaner", organiser)
    page = page_of(organiser, *at, query=f"?next={reverse('event_ideas', args=[ideathon.slug])}", send={"link": "slides"})
    assert "Enter a valid URL." in page
    page = page_of(organiser, *at, query=f"?next={reverse('event_ideas', args=[ideathon.slug])}", send={"link": ""})
    assert "<title>Ideas" in page  # back where they came from, and everything may be empty again
    rockets.refresh_from_db()
    assert not rockets.has_idea and rockets.problem is None and rockets.category == ""


def test_the_ideas_lead_to_the_same_boxes_at_a_hackathon_too(make_event, organiser, team_of, page_of):
    hack = make_event(kind="hackathon", teams=(1, 3))
    give_job(hack, organiser, Job.ORGANISER)
    rockets, _ = team_of(hack, "Asha Rao", "Rockets")
    change = reverse("event_team_work", args=[hack.slug, rockets.pk])
    assert change in page_of(organiser, "event_ideas", hack.slug)
    page = page_of(organiser, "event_team_work", hack.slug, rockets.pk)
    assert "Name of the project" in page and f'href="{reverse("event_team", args=[hack.slug, rockets.pk])}"' in page
    page_of(organiser, "event_team_work", hack.slug, rockets.pk, send={"project_title": "Clean water"})
    assert hack.teams.get().project_title == "Clean water"


def test_the_name_and_the_number_stay_unique(ideathon, organiser, team_of, page_of):
    rockets, _ = team_of(ideathon, "Asha Rao", "Rockets")
    owls, _ = team_of(ideathon, "Ravi Kumar", "Owls")
    Team.objects.filter(pk=owls.pk).update(number="7")
    at = "event_team_details", ideathon.slug, rockets.pk
    page = page_of(organiser, *at)
    assert "Room" not in re.sub(r"<title>.*?</title>", "", page).split("</form>")[-2] and "Mentor" not in page
    page = page_of(organiser, *at, send={"name": "OWLS", "number": "7.0"})
    assert "Another team already has this name." in page and "Another team already has this number." in page
    assert "Rockets</a>" in page  # the page still says which team this is
    page = page_of(organiser, *at, send={"name": "  Rocket   girls ", "number": "8"})
    assert "Saved." in page and "<h1 class=\"heading-3\">Rocket girls</h1>" in page and "8. Rocket girls" in page_of(organiser, "event_teams", ideathon.slug)


# --- The ticked ones -----------------------------------------------------------------------------


def test_ticked_teams_are_deleted_once_someone_is_sure(ideathon, organiser, team_of, page_of, judge_of):
    teams = [team_of(ideathon, name, team)[0] for name, team in (("Asha Rao", "Rockets"), ("Ravi Kumar", "Owls"), ("Neha Joshi", "Bees"))]
    judge_of(Round.objects.create(event=ideathon, name="Round 1"), teams[2])
    ids = [team.pk for team in teams]
    page = page_of(organiser, "event_teams_ticked", ideathon.slug, send={"do": "delete", "ids": ids})
    assert "Delete 3 teams?" in page and "Bees, Owls and Rockets." in page and "The 3 people in them keep their place" in page
    assert ideathon.teams.count() == 3
    page = page_of(organiser, "event_teams_ticked", ideathon.slug, send={"do": "delete", "ids": ids, "sure": "1"})
    assert "2 teams are deleted." in page and "Bees has judges, so it stays. Take the judges off it first." in page
    assert [team.name for team in ideathon.teams.all()] == ["Bees"] and not_in_a_team(ideathon).count() == 2
    assert "Tick at least one team." in page_of(organiser, "event_teams_ticked", ideathon.slug, send={"do": "delete", "ids": ids[:2]})
    page = page_of(organiser, "event_teams_ticked", ideathon.slug, send={"do": "delete", "ids": ids[2:], "from": "team"})
    assert "Delete Bees?" in page and page.count(reverse("event_team", args=[ideathon.slug, ids[2]])) == 2  # both ways back lead to its page
    assert page_of(organiser, "event_teams_ticked", ideathon.slug, send={"do": "room", "ids": ids}) == 404  # there are no rooms here


def test_ticked_teams_move_to_a_room_together(ideathon, organiser, team_of, page_of, judge_of):
    add_rooms(ideathon)
    rockets, owls, bees = [team_of(ideathon, name, team)[0] for name, team in (("Asha Rao", "Rockets"), ("Ravi Kumar", "Owls"), ("Neha Joshi", "Bees"))]
    move = lambda *teams, **send: page_of(organiser, "event_teams_ticked", ideathon.slug, send={"do": "room", "ids": [t.pk for t in teams], **send})  # noqa: E731
    page = move(rockets)
    assert "There are no rooms yet. Add one first." in page and "Add a room" in page
    l502, l503 = [Room.objects.create(event=ideathon, name=name, capacity=most) for name, most in (("L502", 2), ("L503", None))]
    page = move(rockets, owls)
    assert "A room for 2 teams" in page and "L502 (0 of 2 teams)" in page and "L503 (0 teams)" in page
    assert "This field is required." in move(rockets, sure="1", room="")
    assert "3 teams are in L503 now." in move(rockets, owls, bees, sure="1", room=l503.pk)
    assert "L502 holds 2 teams; 0 are already there and you picked 3." in move(rockets, owls, bees, sure="1", room=l502.pk)
    judge_of(Round.objects.create(event=ideathon, name="Round 1"), rockets, owls)
    assert "Move their whole group instead." in move(rockets, sure="1", room=l502.pk)
    assert "2 teams are in L502 now." in move(rockets, owls, sure="1", room=l502.pk)
    assert "Rockets is in no room now." in move(rockets, sure="1", room="none")
    assert tabs(page_of(organiser, "event_teams", ideathon.slug))[-1] == "No room 1"
    page = page_of(organiser, "event_team_details", ideathon.slug, rockets.pk, send={"name": "Rockets", "room": l503.pk})
    assert "moving only this team would put them in two rooms" in page and ideathon.teams.get(pk=rockets.pk).room is None


# --- Rooms ----------------------------------------------------------------------------------------


def test_rooms_with_their_teams(ideathon, organiser, make_person, team_of, page_of, judge_of):
    slug = ideathon.slug
    assert page_of(organiser, "event_rooms", slug) == 404
    add_rooms(ideathon)
    assert "Add a room" in page_of(organiser, "event_rooms", slug)
    assert "Use a room number like L502" in page_of(organiser, "event_rooms", slug, send={"name": "Hall"})
    page = page_of(organiser, "event_rooms", slug, send={"name": "l-502", "capacity": "1"})
    assert "L502 is on the list." in page and rows(page, "room") == ["L502 0 of 1 team"] and "Add another room" in page
    assert "There is already a room L502 in this event." in page_of(organiser, "event_rooms", slug, send={"name": "L502"})
    l502, (rockets, _) = ideathon.rooms.get(), team_of(ideathon, "Asha Rao", "Rockets")
    assert "1 team has no room" in page_of(organiser, "event_rooms", slug)
    Team.objects.filter(pk=rockets.pk).update(room=l502)
    l502.volunteers.add(give_job(ideathon, make_person(full_name="Kavya Nair"), Job.VOLUNTEER)[0])
    page = page_of(organiser, "event_rooms", slug)
    assert rows(page, "room") == ["L502 1 of 1 team Rockets Looked after by Kavya Nair"] and "has no room" not in page
    assert "Saved." in page_of(organiser, "event_room", slug, l502.pk, send={"name": "L503", "capacity": ""})
    assert "There is already a room" not in page_of(organiser, "event_room", slug, l502.pk)
    judges = judge_of(Round.objects.create(event=ideathon, name="Round 1"), rockets)
    assert "Faculty are allocated to teams in L503." in page_of(organiser, "event_room_delete", slug, l502.pk, send={})
    judges.assignments.all().delete()
    assert "L503 is deleted." in page_of(organiser, "event_room_delete", slug, l502.pk, send={})
    assert not ideathon.rooms.exists() and ideathon.teams.get().room is None


# --- Who may do what -------------------------------------------------------------------------------


def test_who_may_look_and_who_may_change(ideathon, organiser, make_person, team_of, page_of):
    add_rooms(ideathon)
    rockets, asha = team_of(ideathon, "Asha Rao", "Rockets")
    l502, slug = Room.objects.create(event=ideathon, name="L502"), ideathon.slug
    volunteer = make_person()
    give_job(ideathon, volunteer, Job.VOLUNTEER)
    looks = [("event_teams",), ("event_team", rockets.pk), ("event_rooms",)]
    boxes = [("event_team_new",), ("event_team_details", rockets.pk), ("event_team_work", rockets.pk), ("event_room", l502.pk), ("team_rules",)]
    sends = [("event_team_people", rockets.pk), ("event_teams_ticked",), ("event_room_delete", l502.pk), ("event_rooms",), *boxes]
    for someone in (volunteer, asha.person):
        assert {page_of(someone, name, slug, *args) for name, *args in looks + boxes} == {403}
        assert {page_of(someone, name, slug, *args, send={"do": "delete"}) for name, *args in sends} == {403}
    change_job(ideathon.jobs.get(person=organiser), switches={"edit_teams": False})
    for name, *args in looks:
        page = page_of(organiser, name, slug, *args)
        assert "Rockets" in page or "L502" in page
        assert not {"Change", "Make a team", "Take out", "Delete", "Tick Rockets", "Add this room"} & {*re.findall(r">([^<>]+)</(?:a|button)>", page)}, name
    assert {page_of(organiser, name, slug, *args) for name, *args in boxes} == {403}
    assert {page_of(organiser, name, slug, *args, send={"do": "delete"}) for name, *args in sends} == {403}


def test_only_the_teams_of_this_event(ideathon, organiser, make_event, team_of, page_of):
    other = make_event(kind="ideathon")
    theirs, place = team_of(other, "Asha Rao", "Rockets")
    for name in ("event_team", "event_team_details", "event_team_work"):
        assert page_of(organiser, name, ideathon.slug, theirs.pk) == 404 and page_of(organiser, name, other.slug, theirs.pk) == 403
    ours, _ = team_of(ideathon, "Ravi Kumar", "Owls")
    leave(place)
    assert page_of(organiser, "event_team_people", ideathon.slug, ours.pk, send={"action": "add", "chosen": place.pk}) == 404


def test_other_kinds_of_events(make_event, organiser, team_of, client):
    """A session has no teams, and a hackathon has pages of its own for them."""
    session, hack = make_event(kind="session"), make_event(kind="hackathon")
    for event in (session, hack):
        give_job(event, organiser, Job.ORGANISER)
    rockets, _ = team_of(hack, "Asha Rao", "Rockets")
    room = Room.objects.create(event=hack, name="L502")
    client.force_login(organiser)
    answer = lambda event, name, *args: client.get(reverse(name, args=[event.slug, *args]))  # noqa: E731
    assert answer(session, "event_teams").status_code == answer(session, "event_rooms").status_code == answer(session, "event_team_new").status_code == 404
    for name, args, theirs in (("event_teams", [], "hackathon_manage_teams"), ("event_team", [rockets.pk], "hackathon_manage_team_edit"),
                               ("event_rooms", [], "hackathon_manage_rooms")):
        assert answer(hack, name, *args)["Location"] == reverse(theirs, args=[hack.slug, *args])
    assert {answer(hack, name, *args).status_code for name, args in (("event_team_new", []), ("event_team_details", [rockets.pk]), ("event_room", [room.pk]))} == {404}


def test_the_pages_speak_of_people(ideathon, organiser, team_of, page_of):
    add_rooms(ideathon)
    rockets, _ = team_of(ideathon, "Asha Rao", "Rockets")
    room = Room.objects.create(event=ideathon, name="L502")
    for name, *args in (("event_teams",), ("event_team_new",), ("event_team", rockets.pk), ("event_team_details", rockets.pk),
                        ("event_team_work", rockets.pk), ("event_rooms",), ("event_room", room.pk)):
        words = re.sub(r"<[^>]+>", " ", page_of(organiser, name, ideathon.slug, *args).split("<main")[1].split("</main>")[0]).lower()
        assert "student" not in words and "faculty" not in words and "hackathon" not in words, name


def test_a_sheet_of_teams_has_what_they_work_on(ideathon, organiser, team_of, client):
    rockets, asha = team_of(ideathon, "Asha Rao", "Rockets")
    ideas.send_idea(asha, title="Sensors", words="In each bin", link="")
    client.force_login(organiser)
    header, *lines = rows_of(client.get(reverse("event_export", args=[ideathon.slug, "teams"])).content)
    assert "Sensors" in lines[0] and "Rockets" in lines[0], header
