"""Mentors: a job for faculty members at a hackathon. They get it on the page Who does what, or by being named as a team's
mentor. All names, IDs and emails here are made up."""

import datetime
from decimal import Decimal

import pytest
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from access.models import EventJob
from access.services import give_job
from events.models import Event
from hackathon import services
from home.cards import cards_for
from judging.models import Assignment, Criterion, Round, Score
from registrations.services import register
from teams.models import Room, Team, TeamMember
from teams.services import set_mentor
from tests.excel import xlsx
from tests.test_people_page import Page, refused

Job = EventJob.Job


@pytest.fixture
def hack(make_event):
    return make_event(title="Mentor Hack", kind="hackathon", teams=(1, 3))


@pytest.fixture
def teacher(make_person):
    """Someone who teaches: teacher("Dr. Asha", "EMP201")."""

    def make(name, employee_id, **extra):
        return make_person(full_name=name, employee_id=employee_id, email=f"{employee_id.lower()}@example.com", kind="faculty", **extra)

    return make


@pytest.fixture
def page(client, hack, admin_user):
    """The page Who does what of the hackathon, with an admin signed in."""
    client.force_login(admin_user)
    return Page(client, hack)


def mentors(event) -> set:
    return set(event.jobs.mentors().values_list("person__full_name", flat=True))


def team_form(client, team, **changes):
    fields = {"name": team.name, "number": team.number, "project_title": "", "project_description": "", "category": "", "room": "",
              "mentor": "", "mentor_name": "", **changes}
    return client.post(reverse("hackathon_manage_team_edit", args=[team.event.slug, team.pk]), fields)


# --- Naming a team's mentor -----------------------------------------------------------------------


def test_choosing_a_teams_mentor_gives_them_the_job(client, page, hack, teacher, admin_user):
    asha, bala, stranger = teacher("Dr. Asha", "EMP201"), teacher("Dr. Bala", "EMP202"), teacher("Dr. Stranger", "EMP203")
    give_job(hack, bala, Job.MENTOR)
    for person in (bala, asha):
        give_job(hack, person, Job.JUDGE)
    team = Team.objects.create(event=hack, name="Rocket")
    form = client.get(reverse("hackathon_manage_team_edit", args=[hack.slug, team.pk])).context["forms"][0]
    assert [person.full_name for person in form.fields["mentor"].queryset] == ["Dr. Asha", "Dr. Bala"]  # judges and mentors, each once
    assert refused(team_form(client, team, mentor=stranger.pk), "Select a valid choice.")

    team_form(client, team, mentor=asha.pk, mentor_name="Prof. Typed Too")
    team.refresh_from_db()
    assert (team.mentor, team.mentor_name) == (asha, "") and mentors(hack) == {"Dr. Asha", "Dr. Bala"}
    assert hack.jobs.mentors().get(person=asha).given_by == admin_user and hack.jobs.judges().filter(person=asha).exists()
    # Another mentor, or one without an account: the first one keeps the job, and may have other teams.
    team_form(client, team, mentor=bala.pk)
    team_form(client, team, mentor_name="Prof. Outside")
    team.refresh_from_db()
    assert (team.mentor, team.mentor_name) == (None, "Prof. Outside") and mentors(hack) == {"Dr. Asha", "Dr. Bala"}


def test_uploads_give_the_job_to_the_faculty_they_name(hack, teacher, admin_user):
    judge, mentor = teacher("Dr. Judge", "EMP201"), teacher("Dr. Mentor", "EMP202")
    give_job(hack, judge, Job.JUDGE)
    give_job(hack, mentor, Job.MENTOR)
    teacher("Dr. Elsewhere", "EMP203")  # on the website, but nothing says that they have anything to do here
    report = services.import_students(hack, xlsx([
        ["Name", "KL ID", "Team", "Mentor"],
        ["Student One", "2300000501", "Alpha", "emp201"],
        ["Student Two", "2300000502", "Beta", "Dr. Mentor"],
        ["Student Three", "2300000503", "Gamma", "Dr. Elsewhere"],
    ]), by=admin_user)
    assert report.problems == [] and mentors(hack) == {"Dr. Judge", "Dr. Mentor"}
    assert {team.name: team.mentor_display for team in hack.teams.all()} == {"Alpha": "Dr. Judge", "Beta": "Dr. Mentor", "Gamma": "Dr. Elsewhere"}
    assert Team.objects.get(name="Gamma").mentor is None
    report = services.import_teams(hack, xlsx([
        ["Team name", "Mentor", "Member 1 name", "Member 1 KL ID"],
        ["Delta", "emp202@example.com", "Student Four", "2300000504"],
        ["Omega", "Prof. Outside", "Student Five", "2300000505"],
    ]), by=admin_user)
    assert report.problems == []
    assert Team.objects.get(name="Delta").mentor == mentor
    assert Team.objects.get(name="Omega").mentor_name == "Prof. Outside" and mentors(hack) == {"Dr. Judge", "Dr. Mentor"}


# --- On the page Who does what --------------------------------------------------------------------


def test_a_new_mentor_gets_the_teams_that_already_named_them(client, page, hack, make_event, teacher):
    late, other = teacher("Dr. Late", "EMP301"), teacher("Dr. Other", "EMP302")
    elsewhere = make_event(title="Other Hack", kind="hackathon")
    for name, written in (("Alpha", "dr late"), ("Beta", "EMP301"), ("Gamma", "Emp301@example.com"), ("Delta", "Dr. Later"), ("Omega", "డా.")):
        Team.objects.create(event=hack, name=name, mentor_name=written)
    Team.objects.create(event=hack, name="Taken", mentor=other)
    Team.objects.create(event=elsewhere, name="Alpha", mentor_name="Dr. Late")
    assert "Make mentor" in page.html(q="EMP301")
    response = client.post(page.url("event_give_job"), {"person": late.pk, "job": "mentor"}, follow=True)
    said = response.content.decode()
    assert "Dr. Late is now a mentor here." in said and "The teams that already named them are theirs now: Alpha, Beta and Gamma." in said
    assert set(late.mentored_teams.values_list("event__title", "name")) == {("Mentor Hack", name) for name in ("Alpha", "Beta", "Gamma")}
    assert not hack.teams.filter(mentor=late).exclude(mentor_name="").exists() and other.mentored_teams.count() == 1
    assert "Teams: Alpha, Beta, Gamma" in said
    # Someone whose name has no letters we know is not everyone who has such a name.
    page.give(teacher("రావు", "EMP303"), "mentor")
    assert Team.objects.get(event=hack, name="Omega").mentor is None


def test_only_faculty_members_mentor_and_only_at_a_hackathon(client, page, hack, make_event, make_person, teacher):
    student, asha = make_person(full_name="Student Example"), teacher("Dr. Asha", "EMP201")
    html = page.html(q="Student Example")
    assert "Make volunteer" in html and "Make mentor" not in html
    assert page.give(student, "mentor").status_code == 403
    assert refused(page.add(name="New Student", id_number="2300000601", job="mentor"), "A mentor is a faculty member.")
    student.refresh_from_db()
    assert not student.is_faculty and not hack.jobs.exists()
    page.add(kind="faculty", name="Dr. New", id_number="EMP601", job="mentor")
    assert mentors(hack) == {"Dr. New"} and "No teams yet" in page.html()
    # There are no switches or rooms to choose.
    row = hack.jobs.mentors().get()
    assert client.get(page.url("event_job", row.pk)).status_code == 404 and f'href="{page.url("event_job", row.pk)}"' not in page.html()
    talk = Page(client, make_event(title="Talk"))
    assert "Mentor" not in talk.html(q="EMP201") and talk.give(asha, "mentor").status_code == 403


def test_organisers_who_add_faculty_make_mentors(client, page, hack, make_person, teacher):
    asha, organiser = teacher("Dr. Asha", "EMP201"), make_person()
    row, _ = give_job(hack, organiser, Job.ORGANISER)
    client.force_login(organiser)
    assert "Make mentor" not in page.html(q="EMP201") and page.give(asha, "mentor").status_code == 403
    row.parts = ["add_judges"]
    row.save()
    assert ">Who does what</a>" in client.get(reverse("hackathon_dashboard", args=[hack.slug])).content.decode()
    html = page.html(q="EMP201")
    assert "Make mentor" in html and "Make volunteer" not in html
    form = client.get(page.url("event_people_add")).context["form"]
    assert "job" not in form.fields and form["kind"].value() == "faculty"  # it can only be a mentor, so only faculty
    page.give(asha, "mentor")
    assert hack.jobs.mentors().get().given_by == organiser


def test_a_mentor_keeps_the_job_while_they_have_teams(client, page, hack, teacher):
    asha = teacher("Dr. Asha", "EMP201")
    row, _ = give_job(hack, asha, Job.MENTOR)
    teams = [Team.objects.create(event=hack, name=name, mentor=asha) for name in ("Rocket", "Comet")]
    said = client.post(page.url("event_job_remove", row.pk), follow=True).content.decode()
    assert "Dr. Asha still mentors Comet and Rocket." in said and mentors(hack) == {"Dr. Asha"}
    for team in teams:
        team_form(client, team)
    said = client.post(page.url("event_job_remove", row.pk), follow=True).content.decode()
    assert "Dr. Asha is no longer a mentor here." in said and not hack.jobs.exists()


def test_mentors_come_from_the_same_excel_as_organisers_and_volunteers(client, page, hack):
    Team.objects.create(event=hack, name="Rocket", mentor_name="Dr. Sheet")
    report = services.import_people(hack, xlsx([
        ["Name", "Role", "Employee ID", "KL ID", "Take attendance"],
        ["Dr. Sheet", "Mentor", "EMP701", "", "Yes"],
        ["Student Example", "mentor", "", "2300000701", ""],
    ]))
    assert report.problems == ["Row 3: a mentor is a faculty member, so this row needs an employee ID."]
    row = hack.jobs.get()
    assert (row.job, row.person.is_faculty, row.parts) == ("mentor", True, [])
    assert row.person.mentored_teams.get().name == "Rocket"


def test_mentors_get_login_details_like_everyone_else_with_a_job(client, page, hack, teacher, admin_user):
    asha, bala = teacher("Dr. Asha", "EMP201"), teacher("Dr. Bala", "EMP202")
    for person, job in ((asha, Job.JUDGE), (asha, Job.MENTOR), (bala, Job.MENTOR)):
        give_job(hack, person, job)
    assert page.html().count(">Email login</button>") == 2
    details = client.get(page.url("hackathon_login_details", "people")).content.decode()
    assert "Dr. Asha" in details and "Dr. Bala" in details
    issued = services.issue_credentials(hack, timezone.now() + datetime.timedelta(days=1), by=admin_user)
    assert [(person.full_name, jobs) for person, jobs, _ in issued] == [("Dr. Asha", "Faculty, Mentor"), ("Dr. Bala", "Mentor")]


# --- What a mentor sees ---------------------------------------------------------------------------


@pytest.fixture
def judged(hack, make_person, teacher):
    """Two teams in L502 with marks from a judge (8.25 and 6.75), each with a mentor of its own."""
    round_ = Round.objects.create(event=hack, name="Idea round", position=1, opens_at=timezone.now(), results_published_at=timezone.now())
    criterion = Criterion.objects.create(round=round_, label="Originality", max_marks=10)
    room = Room.objects.create(event=hack, name="L502")
    judge, _ = give_job(hack, teacher("Dr. Judge", "EMP801"), Job.JUDGE)
    people = {}
    for number, (name, marks) in enumerate((("Rocket", "8.25"), ("Comet", "6.75")), start=1):
        team = Team.objects.create(event=hack, name=name, number=str(number), room=room, project_title=f"{name} project", category="Health")
        student = make_person(full_name=f"{name} Student", student_id=f"230000080{number}", phone=f"900000080{number}", branch="CSE")
        TeamMember.objects.create(team=team, registration=register(event=hack, person=student)[0])
        assignment = Assignment.objects.create(round=round_, faculty=judge, team=team)
        Score.objects.create(assignment=assignment, criterion=criterion, marks=Decimal(marks))
        people[name] = teacher(f"Dr. {name} Mentor", f"EMP81{number}")
        set_mentor(team, people[name])
    Assignment.objects.update(submitted_at=timezone.now())
    return people


def test_a_mentor_sees_their_own_teams_and_never_marks(client, hack, judged, make_person):
    url = reverse("hackathon_mentor_event", args=[hack.slug])
    assert "/signin/" in client.get(url)["Location"]
    client.force_login(judged["Rocket"])
    html = client.get(url).content.decode()
    for shown in ("1. Rocket", "Rocket project", "Health", "L502", "Rocket Student (2300000801) · CSE", "Idea round", "On now"):
        assert shown in html, shown
    for hidden in ("Comet", "8.25", "6.75", "Originality", "Dr. Judge", "9000000801"):
        assert hidden not in html, hidden
    # Nobody else opens it: not a judge here, a student, or a mentor whose job is somewhere else.
    for person in (hack.jobs.judges().get().person, hack.registrations.first().person, make_person(kind="faculty")):
        client.force_login(person)
        assert client.get(url).status_code == 404
    client.force_login(judged["Rocket"])
    for name in ("hackathon_dashboard", "hackathon_manage_teams", "hackathon_marks", "event_people"):
        assert client.get(reverse(name, args=[hack.slug])).status_code == 403


def test_my_events_has_a_card_for_a_mentors_teams(client, hack, judged, teacher):
    mentor = judged["Rocket"]
    card, = cards_for(mentor)
    assert (card.title, card.note, card.button, card.now, card.over) == ("Mentor my teams", "Rocket", "Open my teams", False, False)
    client.force_login(mentor)
    assert f'href="{card.url}"' in client.get(reverse("my_events")).content.decode()
    for name in ("Alpha", "Beta", "Gamma"):
        Team.objects.create(event=hack, name=name, mentor=mentor)
    assert cards_for(mentor)[0].note == "4 teams"
    waiting = teacher("Dr. Waiting", "EMP901")
    give_job(hack, waiting, Job.MENTOR)
    assert cards_for(waiting)[0].note == "The organisers still have to give you teams."
    client.force_login(waiting)
    assert "No teams yet" in client.get(reverse("hackathon_mentor_event", args=[hack.slug])).content.decode()
    # Afterwards the teams are something to look back at, when there were any.
    Event.objects.filter(pk=hack.pk).update(starts_at=timezone.now() - datetime.timedelta(days=2), ends_at=timezone.now() - datetime.timedelta(days=1))
    assert cards_for(mentor)[0].over and cards_for(waiting) == []


def test_a_round_that_ends_on_another_day_says_which():
    def shown(*days):
        times = [datetime.datetime(2026, 12, day, hour, tzinfo=timezone.get_default_timezone()) for day, hour in days]
        round_ = Round(name="Round 1", **dict(zip(("opens_at", "closes_at"), times)))
        return " ".join(render_to_string("hackathon/_round_time.html", {"round": round_}).split("</svg>")[-1].split())

    assert shown((23, 9), (23, 17)) == "Wed 23 Dec, 9:00 AM – 5:00 PM"
    assert shown((23, 9), (26, 17)) == "Wed 23 Dec, 9:00 AM – Sat 26 Dec, 5:00 PM"
    assert shown((23, 9)) == "Wed 23 Dec, 9:00 AM" and shown() == "Time to be announced"
