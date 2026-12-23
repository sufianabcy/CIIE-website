"""Whichever page or sheet someone is added from, the person who is already here is used: never a second account."""

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from events.models import Event
from hackathon import services
from hackathon.models import EventFaculty, Supervisor, Team, TeamMember, Volunteer
from people.models import Person
from registrations.models import Registration
from registrations.services import register
from tests.test_team_import import choose, upload, xlsx

ID, KL_EMAIL, GMAIL = "2300012345", "2300012345@kluniversity.in", "asha@gmail.com"
# How a student can already be here.
STUDENTS = {
    "added from a sheet": {"email": KL_EMAIL, "kl_email": KL_EMAIL, "student_id": ID, "contact_email": GMAIL},
    "signs in with Gmail": {"email": GMAIL, "student_id": ID},
    "signed up with the KL email": {"email": KL_EMAIL, "kl_email": KL_EMAIL, "student_id": ID, "contact_email": GMAIL},
}
FACULTY = {"full_name": "Dr. Kavya", "kind": "faculty", "email": "kavya@gmail.com", "kl_email": "kavya@kluniversity.in", "employee_id": "KLF100"}


@pytest.fixture
def admin_user(make_person):
    person = make_person(full_name="Admin One", is_staff=True)
    person.groups.add(Group.objects.get(name="Admin"))
    return person


@pytest.fixture
def hack(make_event):
    return make_event(title="One Hack", kind=Event.Kind.HACKATHON, team_size_min=1, team_size_max=3)


# --- The ways a student is added: with a KL ID, an email or both ---------------------------------


def student_sheet(client, hack, kl_id, email):
    report = services.import_students(hack, xlsx([["Name", "KL ID", "Email"], ["As Typed", kl_id, email]]))
    assert report.problems == [] and report.created == 1


def team_sheet(client, hack, kl_id, email):
    report = services.import_teams(hack, xlsx([["Team", "Member 1 name", "Member 1 KL ID", "Member 1 email"], ["Rocket", "As Typed", kl_id, email]]))
    assert report.problems == [] and TeamMember.objects.filter(team__name="Rocket").exists()


def volunteer_sheet(client, hack, kl_id, email):
    report = services.import_helpers(hack, xlsx([["Name", "Role", "KL ID", "Email"], ["As Typed", "Volunteer", kl_id, email]]))
    assert report.problems == [] and report.updated == 1


def team_sign_up(client, hack, kl_id, email):
    client.force_login(Person.objects.get(email="leader@gmail.com"))
    data = {"team-team_name": "Rocket", "team-m2_name": "As Typed", "team-m2_student_id": kl_id, "team-m2_email": email}
    assert client.post(reverse("register", args=[hack.slug]), data).status_code == 302


WAYS = [
    (student_sheet, ID, ""), (student_sheet, ID, GMAIL), (student_sheet, f"{ID}.0", KL_EMAIL),
    (team_sheet, ID, ""), (team_sheet, "", GMAIL), (team_sheet, ID, GMAIL), (team_sheet, "", KL_EMAIL),
    (volunteer_sheet, ID, ""), (volunteer_sheet, ID, GMAIL),
    (team_sign_up, ID, ""), (team_sign_up, "", GMAIL), (team_sign_up, ID, GMAIL), (team_sign_up, "", KL_EMAIL),
]


@pytest.mark.parametrize("here", STUDENTS)
@pytest.mark.parametrize(("way", "kl_id", "email"), WAYS, ids=lambda v: getattr(v, "__name__", v) or "blank")
def test_a_student_already_here_is_used_again(client, hack, make_person, here, way, kl_id, email):
    asha = make_person(full_name="Asha Rao", **STUDENTS[here])
    make_person(email="leader@gmail.com")
    before = Person.objects.count()
    way(client, hack, kl_id, email)
    assert Person.objects.count() == before
    asha.refresh_from_db()
    assert (asha.full_name, asha.email, asha.student_id) == ("Asha Rao", STUDENTS[here]["email"], ID)
    assert Registration.objects.filter(event=hack, person=asha).exists() or Volunteer.objects.filter(event=hack, person=asha).exists()


def test_what_one_student_types_about_another_changes_nothing(client, hack, make_person):
    """A leader names a teammate by KL ID and gets their other details wrong: the teammate joins, as they were."""
    leader, mia = make_person(email="leader@gmail.com"), make_person(full_name="Mia Das", email="mia@gmail.com", student_id="2300077777")
    client.force_login(leader)
    url = reverse("register", args=[hack.slug])
    client.post(url, {"team-team_name": "Rocket", "team-m2_name": "Someone", "team-m2_student_id": "2300077777", "team-m2_email": "leader.other@gmail.com"})
    mia.refresh_from_db()
    assert (mia.full_name, mia.email, mia.contact_email) == ("Mia Das", "mia@gmail.com", "")
    assert TeamMember.objects.filter(team__name="Rocket", registration__person=mia).exists()


def test_the_team_form_never_names_the_people_behind_an_id_or_email(client, hack, make_person):
    leader = make_person(email="leader@gmail.com")
    mia = make_person(full_name="Mia Das", email="mia@gmail.com", student_id="2300077777")
    make_person(full_name="Ravi Kumar", email="ravi@gmail.com", student_id="2300054321")
    client.force_login(leader)
    url = reverse("register", args=[hack.slug])
    two_people = {"team-team_name": "Rocket", "team-m2_name": "X", "team-m2_student_id": "2300077777", "team-m2_email": "ravi@gmail.com"}
    page = client.post(url, two_people).content.decode()
    assert "These details belong to different people. Check their email and KL ID." in page
    page = client.post(url, {**two_people, "team-m2_student_id": "2300099999"}).content.decode()
    assert "This email belongs to someone with a different KL ID. Check their email and KL ID." in page
    taken = Team.objects.create(event=hack, name="Comet")
    TeamMember.objects.create(team=taken, registration=register(event=hack, person=mia)[0], is_leader=True)
    page = client.post(url, {**two_people, "team-m2_email": ""}).content.decode()
    assert "This person is already in a team for this hackathon." in page
    assert "Mia" not in page and "Ravi" not in page and "2300054321" not in page


# --- Faculty and staff ----------------------------------------------------------------------------


@pytest.mark.parametrize(("employee_id", "email"), [
    ("KLF100", ""), ("klf100", "kavya@gmail.com"), ("", "kavya@gmail.com"), ("", "kavya@kluniversity.in"), ("KLF100", "kavya@kluniversity.in")])
def test_a_faculty_member_already_here_is_used_again_by_the_staff_sheet(hack, make_person, employee_id, email):
    kavya = make_person(**FACULTY)
    before = Person.objects.count()
    for role, model in (("faculty", EventFaculty), ("supervisor", Supervisor), ("volunteer", Volunteer)):
        report = services.import_staff(hack, xlsx([["Name", "Employee ID", "Email"], ["As Typed", employee_id, email]]), role)
        assert report.problems == [] and model.objects.get(event=hack).person == kavya
    assert Person.objects.count() == before


def test_replacing_the_faculty_list_keeps_everyone_the_sheet_names(client, hack, admin_user, make_person):
    """Named by their KL email while they sign in with another one: they are in the sheet, so they stay."""
    kavya, other = make_person(**FACULTY), make_person(full_name="Dr. Other", email="other@gmail.com", kind="faculty")
    for person in (kavya, other):
        services.add_faculty(hack, person)
    client.force_login(admin_user)
    url = upload(client, hack, "faculty", xlsx([["Name", "Email"], ["Dr. Kavya", "kavya@kluniversity.in"], ["Dr. New", "new@kluniversity.in"]]))
    page = client.post(url, {"action": "check", "old_list": "replace", "col_0": "name", "col_1": "email"}).content.decode()
    assert "1 faculty member not in this sheet will be removed" in page and "Dr. Other" in page
    client.post(url, {"action": "import", "old_list": "replace", "confirm_replace": "1", "col_0": "name", "col_1": "email"})
    assert set(EventFaculty.objects.filter(event=hack).values_list("person__full_name", flat=True)) == {"Dr. Kavya", "Dr. New"}


def test_the_import_check_names_both_people_a_row_mixes_up(client, hack, admin_user, make_person):
    make_person(full_name="Dr. Kavya", email="kavya@gmail.com", employee_id="KLF100", kind="faculty")
    make_person(full_name="Dr. Other", email="other@gmail.com", employee_id="KLF200", kind="faculty")
    client.force_login(admin_user)
    url = upload(client, hack, "faculty", xlsx([["Name", "Employee ID", "Email"], ["Dr. Kavya", "KLF100", "other@gmail.com"]]))
    page = choose(client, url, {0: "name", 1: "employee_id", 2: "email"}).content.decode()
    assert "the employee ID to Dr. Kavya (kavya@gmail.com), the email to Dr. Other (other@gmail.com)" in page
