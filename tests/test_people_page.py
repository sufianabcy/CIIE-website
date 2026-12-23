"""Who does what at an event: the page that gives people their jobs, the same for every kind of event. Mentors have their
own tests. All names, IDs and emails here are made up."""

import re
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook

from access.models import EventJob
from access.parts import ORGANISER_PARTS, PRESETS
from access.services import change_job, give_job
from events.models import Event
from hackathon import services
from hackathon.models import Assignment, Attendance, Criterion, Room, Round, Score, Team, TeamMember
from people.models import Person
from registrations.services import register

Job = EventJob.Job


def xlsx(rows):
    wb = Workbook()
    for row in rows:
        wb.active.append(row)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    buffer.name = "people.xlsx"
    return buffer


@pytest.fixture
def talk(make_event):
    return make_event(title="Design Talk", slug="design-talk")


@pytest.fixture
def hack(make_event, make_person):
    """Two rooms (L502, L503), one open round, a judge per room, a team per room; L502's marks are in (8.25)."""
    event = make_event(title="People Hack", kind="hackathon", team_size_min=1, team_size_max=3)
    now = timezone.now()
    round1 = Round.objects.create(event=event, name="Round 1", opens_at=now - timedelta(hours=1), closes_at=now + timedelta(hours=3))
    criterion = Criterion.objects.create(round=round1, label="Idea", max_marks=10)
    rooms = [Room.objects.create(event=event, name=code) for code in ("L502", "L503")]
    teams, judges = [], []
    for i, room in enumerate(rooms, start=1):
        team = Team.objects.create(event=event, name=f"Team {room.name}", room=room)
        reg, _ = register(event=event, person=make_person(full_name=f"Member {room.name}", email=f"member{i}@example.com"))
        TeamMember.objects.create(team=team, registration=reg)
        judge = make_person(email=f"judge{i}@kluniversity.in", full_name=f"Dr. Judge {i}", employee_id=f"EMP10{i}")
        role = give_job(event, judge, Job.JUDGE)[0]
        services.allocate_room(round1, role, room)
        teams.append(team)
        judges.append(role)
    first = Assignment.objects.get(team=teams[0])
    Score.objects.create(assignment=first, criterion=criterion, marks=Decimal("8.25"))
    first.submitted_at = now
    first.save()
    return {"event": event, "round": round1, "rooms": rooms, "teams": teams, "judges": judges}


class Page:
    """The page Who does what of an event, as the person who is signed in uses it."""

    def __init__(self, client, event):
        self.client, self.event = client, event

    def url(self, name="event_people", *args):
        return reverse(name, args=[self.event.slug, *args])

    def html(self, **search):
        return self.client.get(self.url(), search).content.decode()

    def give(self, person, job):
        return self.client.post(self.url("event_give_job"), {"person": person.pk, "job": job})

    def add(self, **fields):
        return self.client.post(self.url("event_people_add"), {"kind": "student", **fields})

    def change(self, row, **fields):
        return self.client.post(self.url("event_job", row.pk), fields)

    def remove(self, row):
        return self.client.post(self.url("event_job_remove", row.pk))


@pytest.fixture
def page(client):
    return lambda event: Page(client, event)


def refused(response, *words):
    text = response.content.decode()
    return response.status_code == 200 and all(word in text for word in words)


# --- The page -------------------------------------------------------------------------------------


def test_it_lists_who_organises_and_who_volunteers(client, page, hack, admin_user, make_person):
    event = hack["event"]
    give_job(event, make_person(full_name="Org Example", kind="faculty"), Job.ORGANISER)
    row, _ = give_job(event, make_person(full_name="Vol Example"), Job.VOLUNTEER)
    row.rooms.set(hack["rooms"])
    off, _ = give_job(event, make_person(full_name="Away Example"), Job.VOLUNTEER)
    change_job(off, is_active=False)
    client.force_login(admin_user)
    html = page(event).html()
    assert html.count('data-testid="organiser"') == 1 and html.count('data-testid="volunteer"') == 2
    assert "Org Example" in html and "sees the marks" in html and "View all marks · Edit people and teams" in html
    assert "Vol Example" in html and "Rooms: L502, L503" in html
    away = html[:html.index("Vol Example")][html.index("Away Example"):]
    assert ">Off</span>" in away and "No rooms yet" in away
    assert "Dr. Judge 1" not in html  # judges are on the Faculty page
    overview = client.get(reverse("hackathon_dashboard", args=[event.slug])).content.decode()
    assert f'href="{page(event).url()}">Who does what</a>' in overview
    for old in ("helpers/", "supervisors/", "volunteers/add/"):
        assert client.get(f"/manage/{event.slug}/hackathon/{old}")["Location"] == page(event).url()


def test_someone_on_the_website_gets_a_job_on_the_account_they_have(client, page, talk, hack, admin_user, make_person):
    asha = make_person(full_name="Asha Rao", student_id="2300000401", email="2300000401@kluniversity.in")
    client.force_login(admin_user)
    found = page(talk).html(q="2300000401")
    assert found.count('data-testid="found-person"') == 1 and "Asha Rao" in found and "Make volunteer" in found
    assert page(talk).give(asha, "volunteer")["Location"] == page(talk).url()  # nothing more to choose at a talk
    row = talk.jobs.get(person=asha)
    assert row.job == "volunteer" and row.given_by == admin_user
    again = page(talk).html(q="asha")
    assert "Volunteer here" in again and "Make organiser" in again and "Make volunteer" not in again
    # At a hackathon they get rooms, and an organiser gets switches.
    for job in ("volunteer", "organiser"):
        response = page(hack["event"]).give(asha, job)
        assert response["Location"] == page(hack["event"]).url("event_job", hack["event"].jobs.get(person=asha, job=job).pk)
    assert 'Nobody found for "nobody here"' in page(talk).html(q="nobody here")
    assert page(talk).give(asha, "judge").status_code == 403


def test_someone_new_gets_an_account_and_nobody_gets_a_second_one(client, page, talk, admin_user, make_person):
    teacher = make_person(full_name="Dr. Here", employee_id="EMP101", kind="faculty")
    by_email = make_person(email="mail@example.com", full_name="Mail Example")
    client.force_login(admin_user)
    people = Person.objects.count()
    assert page(talk).add(kind="faculty", name="Anything", id_number="emp101", job="organiser").status_code == 302
    page(talk).add(name="Mail Example", id_number="2300000402", email="MAIL@example.com", job="volunteer")
    assert Person.objects.count() == people
    assert set(talk.jobs.values_list("person", "job")) == {(teacher.pk, "organiser"), (by_email.pk, "volunteer")}
    by_email.refresh_from_db()
    assert by_email.student_id == "2300000402"  # filled in, now that we know it

    page(talk).add(kind="faculty", name="New Faculty", id_number="EMP777", email="newfac@example.com", job="organiser")
    page(talk).add(name="New Student", id_number="2300000403", email="newstu@example.com", job="volunteer")
    new_fac, new_stu = Person.objects.get(employee_id="EMP777"), Person.objects.get(student_id="2300000403")
    assert new_fac.is_faculty and new_fac.email == "newfac@example.com"
    assert not new_stu.is_faculty and (new_stu.email, new_stu.contact_email) == ("2300000403@kluniversity.in", "newstu@example.com")

    assert refused(page(talk).add(name="No Id", job="volunteer"), "This field is required.")
    assert refused(page(talk).add(name="No Job", id_number="2300000404"), "This field is required.")
    # What they searched for is filled in: a name, an ID number or an email.
    for typed, box in (("New Name", "name"), ("2300000999", "id_number"), ("a@example.com", "email")):
        form = client.get(page(talk).url("event_people_add"), {"q": typed}).context["form"]
        assert {name for name in ("name", "id_number", "email") if form[name].value()} == {box}


def test_a_job_ends_when_it_is_taken_away(client, page, talk, admin_user, make_person):
    row, _ = give_job(talk, make_person(full_name="Vol Example"), Job.VOLUNTEER)
    client.force_login(admin_user)
    assert client.get(page(talk).url("event_job_remove", row.pk)).status_code == 405
    page(talk).remove(row)
    assert not talk.jobs.exists() and Person.objects.filter(full_name="Vol Example").exists()


# --- Who may give which job -----------------------------------------------------------------------


def test_an_organiser_adds_volunteers_and_only_admins_add_organisers(client, page, talk, hack, make_person):
    organiser, friend = make_person(full_name="Org Example"), make_person(full_name="Friend Example")
    mine, _ = give_job(talk, organiser, Job.ORGANISER)
    client.force_login(organiser)
    html = page(talk).html(q="friend")
    assert "Make volunteer" in html and "Make organiser" not in html
    assert page(talk).give(friend, "organiser").status_code == 403
    page(talk).give(friend, "volunteer")
    row = talk.jobs.volunteers().get()
    assert row.person == friend and row.given_by == organiser
    page(talk).add(name="New Student", id_number="2300000403")  # no job to choose: it can only be a volunteer
    assert talk.jobs.volunteers().count() == 2
    # What a job allows is up to the admins, also their own.
    for theirs in (mine, row):
        assert client.get(page(talk).url("event_job", theirs.pk)).status_code == (403 if theirs == mine else 404)
    assert page(talk).change(mine, is_active="on", see_marks="on").status_code == 403
    assert page(talk).remove(mine).status_code == 403
    page(talk).remove(row)
    assert talk.jobs.volunteers().count() == 1
    # Without the switch they see the people and change nothing, and at another event they see nothing.
    change_job(mine, switches={"give_jobs": False})
    html = page(talk).html(q="friend")
    assert "Org Example" in html and "Give someone a job" not in html and 'data-testid="found-person"' not in html
    assert page(talk).give(friend, "volunteer").status_code == 403
    assert client.get(page(talk).url("event_people_add")).status_code == 403
    assert client.get(page(hack["event"]).url()).status_code == 403


def test_a_hackathon_organiser_chooses_the_rooms_and_not_the_switches(client, page, hack, make_person):
    event, (l502, l503) = hack["event"], hack["rooms"]
    organiser = make_person()
    give_job(event, organiser, Job.ORGANISER)
    row, _ = give_job(event, make_person(), Job.VOLUNTEER, switches={"see_progress": False})
    client.force_login(organiser)
    form = client.get(page(event).url("event_job", row.pk)).context["form"]
    assert list(form.fields) == ["rooms"]
    page(event).change(row, rooms=[l502.pk, l503.pk], see_progress="on", is_active="")
    row.refresh_from_db()
    assert list(row.rooms.all()) == [l502, l503] and "see_progress" not in row.parts and row.is_active


def test_people_without_a_job_here_never_see_the_page(client, page, talk, make_person):
    volunteer = make_person()
    give_job(talk, volunteer, Job.VOLUNTEER)
    assert "/signin/" in client.get(page(talk).url())["Location"]
    for person in (volunteer, make_person(), make_person(kind="faculty")):
        client.force_login(person)
        assert client.get(page(talk).url()).status_code == 403
        assert page(talk).give(person, "volunteer").status_code == 403


# --- The link for volunteers ----------------------------------------------------------------------


def test_a_shared_link_makes_volunteers(client, page, talk, hack, admin_user, make_person):
    organiser, volunteer = make_person(), make_person()
    give_job(talk, organiser, Job.ORGANISER)
    client.force_login(organiser)
    link = client.get(page(talk).url()).context["join_url"]
    assert link in page(talk).html()
    client.force_login(volunteer)
    assert "Volunteer at this event" in client.get(link).content.decode() and not talk.jobs.volunteers().exists()
    assert client.post(link)["Location"] == reverse("door", args=[talk.slug])
    row = talk.jobs.volunteers().get()
    assert row.person == volunteer and client.get(reverse("door", args=[talk.slug])).status_code == 200
    # Someone who was switched off can't switch themselves on again.
    change_job(row, is_active=False)
    assert client.post(link)["Location"] == reverse("event_list")
    row.refresh_from_db()
    assert not row.is_active
    # There is no link at a hackathon, where a volunteer needs rooms, or once the event is over.
    client.force_login(admin_user)
    assert not client.get(page(hack["event"]).url()).context["join_url"]
    Event.objects.filter(pk=talk.pk).update(starts_at=timezone.now() - timedelta(hours=3), ends_at=timezone.now() - timedelta(hours=1))
    assert not client.get(page(talk).url()).context["join_url"]
    client.force_login(make_person())
    assert client.post(link)["Location"] == reverse("event_list") and talk.jobs.volunteers().count() == 1


# --- Menus ----------------------------------------------------------------------------------------


def test_organisers_find_run_events_in_the_menu(client, talk, hack, admin_user, make_person):
    def menu(person):
        client.force_login(person)
        html = client.get(reverse("event_list")).content.decode()
        return {name for name, link in (("run events", 'data-testid="menu-run-events"'), ("admin", 'href="/admin/"')) if link in html}

    organiser, lead, volunteer = [make_person() for _ in range(3)]
    give_job(hack["event"], organiser, Job.ORGANISER, switches={"edit_event": False})
    give_job(talk, lead, Job.ORGANISER)
    give_job(talk, volunteer, Job.VOLUNTEER)
    assert menu(organiser) == {"run events"}
    assert menu(lead) == menu(admin_user) == {"run events", "admin"}  # the admin is where an event's page is edited
    assert menu(volunteer) == menu(make_person()) == set()
    # Whoever runs nothing has what they do at events on My events.
    assert client.get(reverse("manage"))["Location"] == reverse("my_events")
    client.force_login(lead)
    assert "Design Talk" in client.get(reverse("manage")).content.decode()


# --- Switches and ready-made sets -----------------------------------------------------------------


def test_admins_switch_an_organisers_parts_on_and_off(client, page, hack, admin_user, make_person):
    event = hack["event"]
    row, _ = give_job(event, make_person(kind="faculty"), Job.ORGANISER)
    client.force_login(admin_user)
    html = client.get(page(event).url("event_job", row.pk)).content.decode()
    for title in ("Event", "Teams", "Rooms and allocation", "Rounds and rubric", "Marks", "People", "Day of the event"):
        assert f"<legend>{title}</legend>" in html
    assert re.search(r'name="see_marks"[^>]*checked', html) and not re.search(r'name="change_marks"[^>]*checked', html)
    page(event).change(row, is_active="on", change_marks="on", take_attendance="on")
    row.refresh_from_db()
    assert row.is_active and set(row.parts) == {"change_marks", "take_attendance"}
    page(event).change(row, change_marks="on")
    row.refresh_from_db()
    assert not row.is_active and row.parts == ["change_marks"]


def test_a_ready_made_set_fills_the_switches_in_and_saves_nothing(client, page, talk, hack, admin_user, make_person):
    event = hack["event"]
    assert set(PRESETS["floor"][2]) == {"take_attendance", "see_floors"}
    assert set(PRESETS["marks"][2]) == {"see_marks", "change_marks", "reopen_marks", "download"}
    assert set(PRESETS["lead"][2]) == set(ORGANISER_PARTS) - {"publish"}
    row, _ = give_job(event, make_person(), Job.ORGANISER)
    before = list(row.parts)
    client.force_login(admin_user)
    url = page(event).url("event_job", row.pk)
    filled = client.get(url, {"preset": "marks"}).content.decode()
    on = {name for name in ORGANISER_PARTS if re.search(rf'name="{name}"[^>]*checked', filled)}
    assert on == set(PRESETS["marks"][2]) and "Press Save to keep them" in filled
    row.refresh_from_db()
    assert row.parts == before
    client.post(f"{url}?preset=marks", {"is_active": "on", "see_marks": "on", "change_marks": "on"})
    row.refresh_from_db()
    assert set(row.parts) == {"see_marks", "change_marks"}  # what was ticked when they pressed Save
    # They are about marks, so there are none at a talk.
    simple, _ = give_job(talk, make_person(), Job.ORGANISER)
    response = client.get(page(talk).url("event_job", simple.pk))
    assert not response.context["presets"]
    assert [name for name in response.context["form"].fields if name != "is_active"] == [
        "edit_event", "give_jobs", "edit_teams", "download", "take_attendance"]


def test_an_admin_sets_a_volunteers_rooms_and_switches(client, page, hack, admin_user, make_person):
    event, (l502, l503) = hack["event"], hack["rooms"]
    row, _ = give_job(event, make_person(), Job.VOLUNTEER)
    client.force_login(admin_user)
    html = client.get(page(event).url("event_job", row.pk)).content.decode()
    for label in ("Take attendance", "Faculty attendance", "See marking progress", "See floor lists", "L502", "L503"):
        assert label in html
    page(event).change(row, is_active="on", rooms=[l502.pk, l503.pk], take_attendance="on")
    row.refresh_from_db()
    assert list(row.rooms.all()) == [l502, l503] and row.parts == ["take_attendance"]


# --- Volunteers at a hackathon --------------------------------------------------------------------


def test_volunteers_see_and_mark_only_their_rooms_and_never_marks(client, hack, admin_user, make_person):
    event, round1, (l502, _) = hack["event"], hack["round"], hack["rooms"]
    row, _ = give_job(event, make_person(full_name="Vol Example"), Job.VOLUNTEER)
    client.force_login(row.person)
    today = reverse("hackathon_volunteer_today", args=[event.slug])
    empty = client.get(today).content.decode()
    assert 'data-testid="no-rooms"' in empty and "Team L502" not in empty
    row.rooms.set([l502])
    html = client.get(today).content.decode()
    assert "Your rooms" in html and "Team L502" in html and "Member L502" in html and "Dr. Judge 1" in html
    assert "Team L503" not in html and "Member L503" not in html and "Dr. Judge 2" not in html
    assert "done" in html and "8.25" not in html  # whether marks are in, never the marks
    floors = client.get(reverse("hackathon_floors", args=[event.slug])).content.decode()
    assert "Team L503" not in floors
    mark = reverse("hackathon_attendance_mark", args=[event.slug])
    member = hack["teams"][0].members.get().registration
    assert client.post(mark, {"round": round1.pk, "team": hack["teams"][0].pk, "present": "1", "members": [member.pk]}).status_code == 404
    client.post(mark, {"round": round1.pk, "faculty": hack["judges"][0].pk, "present": "0"})
    assert not Attendance.objects.get(faculty=hack["judges"][0]).present
    assert client.post(mark, {"round": round1.pk, "faculty": hack["judges"][1].pk, "present": "1"}).status_code == 403
    change_job(row, switches={"see_progress": False})
    assert "done" not in client.get(today).content.decode().split("Your rooms")[1]
    export = client.get(reverse("hackathon_attendance_export", args=[event.slug]))
    assert b"Team L503" not in export.content
    # Admins and organisers see every room.
    organiser = make_person()
    give_job(event, organiser, Job.ORGANISER)
    for viewer in (admin_user, organiser):
        client.force_login(viewer)
        everything = client.get(reverse("hackathon_floors", args=[event.slug])).content.decode()
        assert "Team L502" in everything and "Team L503" in everything


def test_a_volunteer_never_judges_the_teams_they_take_attendance_for(client, page, hack, admin_user):
    event, round1, (l502, l503) = hack["event"], hack["round"], hack["rooms"]
    judge = hack["judges"][0]  # judges Team L502
    row, _ = give_job(event, judge.person, Job.VOLUNTEER)
    client.force_login(admin_user)
    assert refused(page(event).change(row, is_active="", rooms=[l502.pk]), "Dr. Judge 1 judges Team L502 in L502, so they can&#x27;t volunteer there.")
    row.refresh_from_db()
    assert not row.rooms.exists() and row.is_active  # nothing of a refused page is kept
    # Volunteering in the other room is fine; then they can't be allocated to judge there.
    page(event).change(row, is_active="on", rooms=[l503.pk])
    assert row.rooms.get() == l503
    round2 = Round.objects.create(event=event, name="Round 2", position=2)
    with pytest.raises(ValidationError, match="volunteer in L503"):
        services.allocate_room(round2, judge, l503)
    report = services.import_allocations(event, xlsx([["Round", "Faculty", "Team"], ["Round 2", judge.person.email, "Team L503"]]))
    assert "volunteer in L503" in report.problems[0]
    assert not Assignment.objects.filter(round=round2).exists()
    # If a team they judge is moved into their room later, they still can't mark its attendance.
    team = hack["teams"][0]
    team.room = l503
    team.save()
    client.force_login(judge.person)
    mark = client.post(reverse("hackathon_attendance_mark", args=[event.slug]), {"round": round1.pk, "team": team.pk, "present": "1"})
    assert mark.status_code == 404  # student attendance is taken with attendance links now


# --- Judges, at an event that is no hackathon -------------------------------------------------------


@pytest.fixture
def ideathon(make_event, make_person):
    """One round and two teams. Prof. Asha marks both of them."""
    event = make_event(title="Idea Sprint", kind="ideathon")
    round_ = Round.objects.create(event=event, name="Final")
    judge = give_job(event, make_person(full_name="Prof. Asha", email="asha@example.com", employee_id="EMP601"), Job.JUDGE)[0]
    teams = [Team.objects.create(event=event, name=name) for name in ("Rocket", "Comet")]
    for team in teams:
        Assignment.objects.create(round=round_, faculty=judge, team=team)
    return {"event": event, "judge": judge, "teams": teams}


def test_judges_are_on_the_same_page_with_their_teams(client, page, ideathon, admin_user, make_person):
    event, other = ideathon["event"], make_person(full_name="Prof. Ravi", kind="faculty", employee_id="EMP602")
    client.force_login(admin_user)
    html = page(event).html(q="ravi")
    assert html.count('data-testid="judge"') == 1 and "Teams: Comet, Rocket" in html and "Make judge" in html and "Mentor" not in html
    assert page(event).give(other, "judge")["Location"] == page(event).url()
    assert event.jobs.get(person=other).job == "judge" and "No teams yet" in page(event).html()
    assert client.get(reverse("hackathon_manage_faculty", args=[event.slug]))["Location"] == page(event).url()  # where a hackathon lists them
    student = make_person(full_name="Stu Dent", student_id="2300000801")
    assert "Make judge" not in page(event).html(q="2300000801") and page(event).give(student, "judge").status_code == 403


def test_a_judge_with_teams_is_switched_off_and_comes_back(client, page, ideathon, admin_user):
    event, judge = ideathon["event"], ideathon["judge"]
    client.force_login(admin_user)
    page(event).remove(judge)
    judge.refresh_from_db()
    assert not judge.is_active and judge.assignments.count() == 2 and "they were switched off instead" in page(event).html()
    page(event).change(judge, is_active="on")
    judge.refresh_from_db()
    assert judge.is_active
    Assignment.objects.all().delete()
    page(event).remove(judge)
    assert not event.jobs.exists()


def test_adding_judges_needs_its_switch(client, page, ideathon, make_person):
    event, organiser = ideathon["event"], make_person(full_name="Org Example")
    mine, _ = give_job(event, organiser, Job.ORGANISER)
    teacher = make_person(full_name="Prof. Ravi", kind="faculty", employee_id="EMP602")
    client.force_login(organiser)
    assert "Prof. Asha" in page(event).html() and "Make judge" not in page(event).html(q="ravi")
    assert page(event).give(teacher, "judge").status_code == 403 and page(event).remove(ideathon["judge"]).status_code == 403
    change_job(mine, switches={"add_judges": True})
    assert "Make judge" in page(event).html(q="ravi")
    page(event).give(teacher, "judge")
    assert event.jobs.judges().count() == 2


def test_judges_get_their_login_details_from_that_page(client, page, ideathon, admin_user, django_capture_on_commit_callbacks):
    event = ideathon["event"]
    client.force_login(admin_user)
    html, url = page(event).html(), reverse("hackathon_login_details", args=[event.slug, "faculty"])
    assert "Email the judges their login details" in html and url in html
    details = client.get(url).content.decode()
    assert "Send to the 1 " in details and f'href="{page(event).url()}"' in details
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(url, {"person": ideathon["judge"].person.pk})["Location"] == page(event).url()
    assert [message.to for message in mail.outbox] == [["asha@example.com"]]


# --- Excel and login details ----------------------------------------------------------------------


def test_organisers_and_volunteers_from_excel(client, hack, admin_user, make_person):
    event = hack["event"]
    known = make_person(email="2300000601@kluniversity.in", full_name="Known Student", student_id="2300000601")
    client.force_login(admin_user)
    start = client.get(reverse("hackathon_import_start", args=[event.slug]) + "?kind=people").content.decode()
    assert "Organisers, volunteers and mentors" in start
    response = client.post(reverse("hackathon_upload", args=[event.slug, "people"]), {"file": xlsx([
        ["Name", "Role", "Employee ID", "KL ID", "Email", "Rooms", "Change marks"],
        ["Dr. New Org", "Supervisor", "EMP401", "", "neworg@example.com", "", "Yes"],  # what older sheets call an organiser
        ["Known Student", "volunteer", "", "2300000601", "", "L502, l503", "Yes"],
        ["Lost Room", "Volunteer", "", "2300000602", "", "Z999", ""],
        ["Bad Role", "Judge", "EMP402", "", "", "", ""],
        ["No Id", "Volunteer", "", "", "noid@example.com", "", ""],
        ["Both Ids", "Organiser", "EMP403", "2300000603", "", "", ""],
    ])})
    check = client.post(response["Location"], {"action": "check"}).content.decode()
    assert "Row 4: no room Z999 in this event." in check and "Row 5: the role &quot;Judge&quot; isn&#x27;t Organiser, Volunteer or Mentor." in check
    for line in (6, 7):
        assert f"Row {line}: needs an employee ID or a KL ID, and only one of them." in check
    assert not event.jobs.organisers().exists()
    client.post(response["Location"], {"action": "import"})
    organiser, volunteer = event.jobs.organisers().get(), event.jobs.volunteers().get()
    assert organiser.person.employee_id == "EMP401" and organiser.person.is_faculty and "change_marks" in organiser.parts
    assert organiser.given_by == admin_user
    assert volunteer.person == known and sorted(room.name for room in volunteer.rooms.all()) == ["L502", "L503"]
    assert "change_marks" not in volunteer.parts
    assert Person.objects.filter(student_id="2300000601").count() == 1 and not Person.objects.filter(student_id="2300000602").exists()
    # The sample file has a column for each thing it explains, and reads back without problems.
    sample = client.get(reverse("hackathon_template", args=[event.slug, "people"]))
    report = services.import_people(event, BytesIO(sample.content))
    assert report.problems == [] and report.created == 1


def test_a_sheet_gives_only_the_jobs_that_an_event_has(ideathon):
    report = services.import_people(ideathon["event"], xlsx([
        ["Name", "Role", "Employee ID"], ["Dr. Org", "Organiser", "EMP401"], ["Dr. Guide", "Mentor", "EMP402"]]))
    assert report.problems == ["Row 3: the role \"Mentor\" isn't Organiser or Volunteer."]
    assert not ideathon["event"].jobs.mentors().exists() and ideathon["event"].jobs.organisers().count() == 1


def test_a_cell_that_is_neither_yes_nor_no_leaves_the_switch_alone(hack):
    report = services.import_people(hack["event"], xlsx([
        ["Name", "Role", "Employee ID", "Download Excel files", "Publish results"], ["Dr. Org", "Organiser", "EMP401", "maybe", "no"]]))
    row = hack["event"].jobs.organisers().get()
    assert "download" in row.parts and "publish" not in row.parts
    assert report.problems == [] and report.warnings == ['Row 2: "maybe" under Download Excel files isn\'t Yes or No, so that switch stayed as it was.']


def test_only_admins_upload_that_sheet(client, hack, make_person):
    organiser = make_person()
    give_job(hack["event"], organiser, Job.ORGANISER, switches={"import": True})
    client.force_login(organiser)
    response = client.post(reverse("hackathon_upload", args=[hack["event"].slug, "people"]), {"file": xlsx([["Name", "Role", "KL ID"]])})
    assert response.status_code == 403


def test_an_admin_emails_them_their_login_details(client, page, hack, talk, admin_user, make_person, django_capture_on_commit_callbacks):
    event = hack["event"]
    give_job(event, make_person(email="o1@example.com", full_name="Org One", employee_id="EMP501", kind="faculty"), Job.ORGANISER)
    give_job(event, make_person(email="v1@example.com", full_name="Vol One", student_id="2300000701"), Job.VOLUNTEER)
    client.force_login(admin_user)
    html = page(event).html()
    assert "Email login details" in html and html.count(">Email login</button>") == 2
    assert "Email login" not in page(talk).html()
    url = reverse("hackathon_login_details", args=[event.slug, "people"])
    details = client.get(url).content.decode()
    assert "Send to the 2 " in details and f'href="{page(event).url()}"' in details
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(url, {"scope": "remaining"})["Location"] == page(event).url()
    assert sorted(m.to[0] for m in mail.outbox) == ["o1@example.com", "v1@example.com"]
    assert "My events shows what you do at each event" in mail.outbox[0].body
    assert "2 of 2 already have their login details" in client.get(url).content.decode()
    other = make_person(email="o2@example.com", employee_id="EMP502", kind="faculty")
    give_job(event, other, Job.ORGANISER, switches={"make_logins": True})
    client.force_login(other)
    assert client.get(url).status_code == 403  # admins only, even with "make faculty passwords"
