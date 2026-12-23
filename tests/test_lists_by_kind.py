"""The lists of people and teams, and the Excel uploads, have only what an event has: a session has no teams, and only a
hackathon has rooms and mentors."""

import re
from io import BytesIO

import pytest
from django.urls import reverse
from openpyxl import Workbook

from access.models import EventJob
from access.services import change_job, give_job
from hackathon.imports import kinds_for, targets
from hackathon.models import ImportUpload, Team, TeamMember
from registrations.services import register

pytestmark = pytest.mark.django_db
Job = EventJob.Job


@pytest.fixture
def run(make_event, organiser, client):
    """An event of this kind, with someone signed in who may do everything an organiser can."""

    def make(kind):
        event = make_event(kind=kind, title=f"{kind.title()} one")
        row, _ = give_job(event, organiser, Job.ORGANISER)
        change_job(row, switches=dict.fromkeys(["import", "manage_fields", "add_judges"], True))
        client.force_login(organiser)
        return event

    return make


@pytest.fixture
def open_page(client):
    def get(name, event, *args, **search):
        answer = client.get(reverse(f"hackathon_{name}", args=[event.slug, *args]), search)
        assert answer.status_code == 200, (name, answer.status_code)
        return answer.content.decode()

    return get


def headers(html) -> list[str]:
    """The words above the first table's columns."""
    head = re.search(r"<thead>(.*?)</thead>", html, re.S)[1]
    return [text for cell in re.findall(r"<th[^>]*>(.*?)</th>", head, re.S) if (text := re.sub(r"<[^>]+>", "", cell).strip())]


def labels(html) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", " ".join(re.findall(r"<label.*?</label>", html, re.S))).split())


def xlsx(*rows):
    wb = Workbook()
    for row in rows:
        wb.active.append(row)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    buffer.name = "sheet.xlsx"
    return buffer


# --- People and teams ---------------------------------------------------------------------------------


def test_a_session_lists_people_without_teams(run, open_page, client, make_person):
    event = run("session")
    register(event=event, person=make_person(full_name="Asha Rao"))
    page = open_page("manage_students", event)
    assert {"Team", "Room"}.isdisjoint(headers(page)) and "Asha Rao" in page and "Add a person" in page
    assert "Not in a team" not in page and "Put in a team" not in page and "Everyone who has a place" in page
    assert "Team" not in labels(open_page("manage_student_add", event))
    client.post(reverse("hackathon_manage_student_add", args=[event.slug]), {"d-f_name": "Ravi Kumar", "d-f_student_id": "2300000901"})
    ravi = event.registrations.get(person__full_name="Ravi Kumar")
    assert ravi.is_confirmed and "Team" not in labels(open_page("manage_student_edit", event, ravi.pk))


def test_an_ideathon_has_teams_but_no_rooms_and_no_mentors(run, open_page, make_person):
    event = run("ideathon")
    team = Team.objects.create(event=event, name="Rocket")
    TeamMember.objects.create(team=team, registration=register(event=event, person=make_person(full_name="Asha Rao"))[0])
    people = open_page("manage_students", event)
    assert "Team" in headers(people) and "Room" not in headers(people) and "Not in a team" in people
    teams = open_page("manage_teams", event)
    assert {"Room", "Mentor"}.isdisjoint(headers(teams)) and "Move to a room" not in teams and "Asha Rao" in teams
    boxes = labels(open_page("manage_team_edit", event, team.pk))
    assert "Project title" in boxes and "Room" not in boxes and "Mentor" not in boxes


def test_a_hackathon_has_them_all(run, open_page, make_person):
    event = run("hackathon")
    team = Team.objects.create(event=event, name="Rocket")
    TeamMember.objects.create(team=team, registration=register(event=event, person=make_person(full_name="Asha Rao"))[0])
    people, teams = open_page("manage_students", event), open_page("manage_teams", event)
    assert "Add a student" in people and {"Team", "Room"} <= set(headers(people)) and {"Room", "Mentor"} <= set(headers(teams))
    assert "Move to a room" in teams
    boxes = labels(open_page("manage_team_edit", event, team.pk))
    assert "Room" in boxes and "Mentor" in boxes


def test_a_team_is_saved_without_the_boxes_it_doesnt_have(run, client, make_person):
    event = run("pitching")
    member = register(event=event, person=make_person(full_name="Asha Rao"))[0]
    client.post(reverse("hackathon_manage_team_add", args=[event.slug]), {"name": "Rocket", "project_title": "Clean water", "members": [member.pk]})
    assert event.teams.get().project_title == "Clean water"


# --- Excel uploads --------------------------------------------------------------------------------------


def test_only_the_sheets_that_an_event_needs(run):
    sheets = lambda event, admin=True: list(kinds_for(event, admin=admin))  # noqa: E731
    assert sheets(run("session")) == ["students", "people"]
    assert sheets(run("ideathon")) == sheets(run("pitching")) == ["students", "teams", "faculty", "people", "allocations"]
    hack = run("hackathon")
    assert sheets(hack) == ["students", "teams", "faculty", "people", "allocations", "rooms"]
    assert sheets(hack, admin=False) == ["students", "teams", "faculty", "allocations", "rooms"]  # an admin alone makes organisers
    assert kinds_for(hack, admin=True)["students"] == "Students (one row per student)"
    assert kinds_for(run("session"), admin=True)["students"] == "People who take part (one row per person)"


def test_only_the_columns_that_an_event_needs(run):
    columns = lambda event, kind: {target.key for target in targets(event, kind)}  # noqa: E731
    session, ideathon, hack = run("session"), run("ideathon"), run("hackathon")
    about_teams = {"team", "team_number", "project_title", "project_description", "category"}
    assert not (about_teams | {"room", "mentor"}) & columns(session, "students")
    assert about_teams <= columns(ideathon, "students") and not {"room", "mentor"} & columns(ideathon, "students")
    assert about_teams | {"room", "mentor"} <= columns(hack, "students")
    assert "room" not in columns(ideathon, "allocations") and "room" in columns(hack, "allocations")
    # In the sheet with everyone's jobs: the switches that mean something at the event.
    assert "take_attendance" in columns(session, "people") and not {"change_marks", "rooms", "see_floors"} & columns(session, "people")
    assert "change_marks" in columns(ideathon, "people") and "see_floors" not in columns(ideathon, "people")
    role = lambda event: next(target.label for target in targets(event, "people") if target.key == "role")  # noqa: E731
    assert role(session) == "Role (Organiser or Volunteer)" and role(hack) == "Role (Organiser, Volunteer or Mentor)"


def test_a_sheet_for_something_else_is_refused(run, client, admin_user):
    session = run("session")
    upload = lambda kind: client.post(reverse("hackathon_upload", args=[session.slug, kind]), {"file": xlsx(["Name"])})  # noqa: E731
    assert upload("teams").status_code == 404 and upload("rooms").status_code == 404
    assert upload("people").status_code == 403  # there is such a sheet, for admins
    client.force_login(admin_user)
    assert upload("people").status_code == 302 and upload("faculty").status_code == 404
    assert ImportUpload.objects.count() == 1


def test_a_sheet_of_teams_with_a_column_for_rooms(run, client):
    """An ideathon leaves the rooms out, and takes the rest."""
    event = run("ideathon")
    page = client.get(reverse("hackathon_import_start", args=[event.slug])).content.decode()
    assert "Teams (one row per team, with its members)" in page and "Rooms" not in page and "Judges (one row per person)" in page
    step = client.post(reverse("hackathon_upload", args=[event.slug, "teams"]), {"file": xlsx(
        ["Team name", "Room", "Member 1 name", "Member 1 email", "Member 2 name", "Member 2 email"],
        ["Rocket", "L502", "Asha Rao", "asha@example.com", "Ravi Kumar", "ravi@example.com"])})["Location"]
    check = client.post(step, {"action": "check"}).content.decode()
    assert "Row " not in check  # nothing to correct
    done = client.post(step, {"action": "import"}, follow=True).content.decode()
    team = event.teams.get()
    assert (team.name, team.members.count(), team.room) == ("Rocket", 2, None) and "Back to Ideathon one" in done


def test_a_session_takes_its_people_from_a_sheet(run, client):
    event = run("session")
    step = client.post(reverse("hackathon_upload", args=[event.slug, "students"]), {"file": xlsx(
        ["Name", "KL ID", "Team name"], ["Asha Rao", "2300000911", "Rocket"], ["Ravi Kumar", "2300000912", ""])})["Location"]
    assert "Form teams by" not in client.get(step).content.decode()
    client.post(step, {"action": "check"}), client.post(step, {"action": "import"})
    assert sorted(event.registrations.values_list("person__full_name", flat=True)) == ["Asha Rao", "Ravi Kumar"] and not event.teams.exists()
