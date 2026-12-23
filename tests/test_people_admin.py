import importlib

import pytest
from django.apps import apps
from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.urls import reverse

from access.services import change_job, give_job
from people.models import Person

ADD = "/admin/people/person/add/"


def _post(client, url, **data):
    base = {"is_active": "on", "temp_password_expires_at_0": "", "temp_password_expires_at_1": ""}
    return client.post(url, {**base, **data})


def test_add_person_asks_student_or_faculty_first(client, admin_user):
    client.force_login(admin_user)
    chooser = client.get(ADD).content.decode()
    assert "?type=student" in chooser and "?type=faculty" in chooser and 'name="email"' not in chooser
    faculty = client.get(ADD + "?type=faculty").content.decode()
    assert 'name="employee_id"' in faculty and 'name="kl_email"' in faculty and "Department" in faculty
    for name in ("institution", "year_of_study", "student_id", "kl_verified_at_0"):
        assert f'name="{name}"' not in faculty, name
    student = client.get(ADD + "?type=student").content.decode()
    for name in ("institution", "year_of_study", "student_id", "kl_email", "branch"):
        assert f'name="{name}"' in student, name
    assert 'name="employee_id"' not in student and 'name="kl_verified_at_0"' not in student
    assert 'name="is_admin"' in student and 'name="groups"' not in student


def test_faculty_form_saves_only_faculty_details(client, admin_user):
    client.force_login(admin_user)
    response = _post(client, ADD + "?type=faculty", kind="faculty", email="newfac@kluniversity.in", full_name="Dr. New",
                     phone="9000000001", branch="CSE", employee_id="KLF900", kl_email="newfac@kluniversity.in",
                     institution="Somewhere", year_of_study="3", student_id="999")
    assert response.status_code == 302, response.content[-2000:]
    person = Person.objects.get(email="newfac@kluniversity.in")
    assert (person.kind, person.employee_id, person.branch) == ("faculty", "KLF900", "CSE")
    assert (person.institution, person.year_of_study, person.student_id) == ("", "", "")  # not saved from a faculty form
    assert person.is_faculty and not person.has_usable_password() and person.kl_verified_at is not None
    no_id = _post(client, ADD + "?type=faculty", kind="faculty", email="noid@example.com", full_name="Dr. NoId", employee_id="")
    assert b"Faculty need an employee ID." in no_id.content


def test_student_form_does_not_save_faculty_details(client, admin_user):
    client.force_login(admin_user)
    _post(client, ADD + "?type=student", kind="student", email="stu@example.com", full_name="Stu", phone="9000000002",
          institution="KL University", branch="CSE", year_of_study="2", student_id="2300011111", employee_id="KLF1")
    person = Person.objects.get(email="stu@example.com")
    assert (person.kind, person.student_id, person.year_of_study, person.employee_id) == ("student", "2300011111", "2", "")
    assert not person.is_faculty


def test_employee_id_is_unique_ignoring_case(client, admin_user, make_person):
    make_person(email="a@example.com", employee_id="KLF100", kind="faculty")
    client.force_login(admin_user)
    response = _post(client, ADD + "?type=faculty", kind="faculty", email="b@example.com", full_name="Dr. B", employee_id="klf100")
    assert b"Someone already uses this employee ID" in response.content
    with pytest.raises(IntegrityError), transaction.atomic():
        make_person(email="c@example.com", employee_id="klf100")


def test_only_superusers_make_someone_an_admin(client, admin_user, superuser, make_person):
    person = make_person(email="role@example.com", kind="student")
    url = reverse("admin:people_person_change", args=[person.pk])
    data = {"kind": "student", "email": person.email, "full_name": person.full_name, "phone": person.phone,
            "institution": person.institution, "branch": "", "year_of_study": "", "kl_email": "", "student_id": ""}
    client.force_login(admin_user)
    _post(client, url, **data, is_admin="on")
    person.refresh_from_db()
    assert not person.is_portal_admin and not person.is_staff
    client.force_login(superuser)
    _post(client, url, **data, is_admin="on")
    person.refresh_from_db()
    assert person.is_portal_admin and person.is_staff
    # They stay one when their type changes, and until a superuser takes the tick away.
    faculty_data = {"kind": "faculty", "email": person.email, "full_name": person.full_name, "phone": person.phone,
                    "branch": "ECE", "employee_id": "KLF555", "kl_email": ""}
    assert _post(client, url, **faculty_data, is_admin="on").status_code == 302
    client.force_login(admin_user)
    assert _post(client, url, **faculty_data).status_code == 302
    person.refresh_from_db()
    assert person.is_faculty and person.is_portal_admin
    client.force_login(superuser)
    _post(client, url, **faculty_data)
    person.refresh_from_db()
    assert not person.is_portal_admin and not person.is_staff


def test_the_people_list_shows_and_finds_who_does_what(client, admin_user, make_person, make_event):
    event = make_event(title="Pitch Night")
    organiser = make_person(full_name="Org Person", kind="faculty", employee_id="KLF7")
    volunteer = make_person(full_name="Vol Person")
    give_job(event, organiser, "organiser")
    row, _ = give_job(event, volunteer, "volunteer")
    client.force_login(admin_user)
    people = reverse("admin:people_person_changelist")

    def listed(**filters):
        return set(client.get(people, filters).context["cl"].queryset)

    page = client.get(people, {"kind__exact": "faculty"}).content.decode()
    assert "Org Person" in page and "Organiser</span>" in page and "KLF7" in page and "Vol Person" not in page
    assert listed(does="organiser") == {organiser} and listed(does="volunteer") == {volunteer} and listed(does="admin") == {admin_user}
    theirs = client.get(reverse("admin:people_person_change", args=[organiser.pk])).content.decode()
    assert f'Organiser: <a href="{reverse("event_people", args=[event.slug])}">Pitch Night</a>' in theirs
    change_job(row, is_active=False)
    assert listed(does="volunteer") == set()


def test_migration_gives_everyone_a_type_and_keeps_roles(make_person):
    migration = importlib.import_module("people.migrations.0003_person_kind")
    faculty, coordinators = [Group.objects.get_or_create(name=name)[0] for name in ("Faculty", "Coordinator")]
    with_id = make_person(email="x@example.com", employee_id="E1")
    in_group = make_person(email="y@example.com")
    in_group.groups.add(faculty, coordinators)
    student_coordinator = make_person(email="z@example.com")
    student_coordinator.groups.add(coordinators)
    Person.objects.update(kind="student")
    migration.set_kinds(apps, None)
    assert Person.objects.get(pk=with_id.pk).kind == "faculty"
    assert Person.objects.get(pk=in_group.pk).kind == "faculty"
    assert Person.objects.get(pk=student_coordinator.pk).kind == "student"
    assert set(Person.objects.get(pk=in_group.pk).groups.values_list("name", flat=True)) == {"Faculty", "Coordinator"}


def test_an_email_already_on_the_portal_is_a_form_error_not_a_crash(client, admin_user, make_person):
    existing = make_person(email="test@faculty.com", full_name="Existing One")
    client.force_login(admin_user)
    for email in ("test@faculty.com", "Test@Faculty.com"):
        response = _post(client, ADD + "?type=faculty", kind="faculty", email=email, full_name="Dr. Copy", employee_id="KLF321")
        assert response.status_code == 200
        assert b"Someone already uses this email" in response.content and b"Existing One" in response.content
    clash = _post(client, ADD + "?type=student", kind="student", email="new@example.com", full_name="New", kl_email="TEST@faculty.com")
    assert b"Someone already uses this email" in clash.content
    assert Person.objects.filter(email__iexact="test@faculty.com").count() == 1
    # Saving someone with their own email again is fine.
    url = reverse("admin:people_person_change", args=[existing.pk])
    ok = _post(client, url, kind="student", email="test@faculty.com", full_name="Existing One", phone=existing.phone,
               institution=existing.institution, branch="", year_of_study="", kl_email="", student_id="")
    assert ok.status_code == 302


# --- No unique clash ever gives a 500 -------------------------------------------------------------


def test_exact_bug_existing_email_in_other_case_is_a_form_error(client, admin_user, make_person):
    make_person(email="test@facutly.com", full_name="First Faculty", kind="faculty", employee_id="KLF1")
    client.force_login(admin_user)
    response = _post(client, ADD + "?type=faculty", kind="faculty", email="TEST@facutly.com", full_name="Again", employee_id="KLF2")
    assert response.status_code == 200
    assert b"Someone already uses this email: First Faculty (Faculty)." in response.content and b"Open their page" in response.content


def test_kl_id_clash_is_a_form_error(client, admin_user, make_person):
    make_person(email="one@example.com", student_id="2300011111", full_name="Has The ID")
    client.force_login(admin_user)
    response = _post(client, ADD + "?type=student", kind="student", email="two@example.com", full_name="Two", student_id="2300011111")
    assert b"Someone already uses this KL ID: Has The ID (Student)." in response.content


def test_a_race_at_save_time_becomes_a_message(client, admin_user, monkeypatch):
    from django.contrib.admin import ModelAdmin

    def boom(*args, **kwargs):
        raise IntegrityError("duplicate key value violates unique constraint")

    monkeypatch.setattr(ModelAdmin, "save_model", boom)
    client.force_login(admin_user)
    response = _post(client, ADD + "?type=student", kind="student", email="race@example.com", full_name="Race")
    assert response.status_code == 302
    page = client.get(response["Location"]).content.decode()
    assert "Not saved: someone else already uses that email" in page


def test_portal_forms_turn_clashes_into_form_errors(client, admin_user, make_person, make_event):
    from events.models import Event
    from hackathon.models import Room, Team
    from registrations.services import register

    event = make_event(kind=Event.Kind.HACKATHON)
    client.force_login(admin_user)
    slug = event.slug
    make_person(email="taken@example.com", student_id="2300099999", employee_id="KLF77")
    # A KL ID and an email that belong to two different people.
    make_person(email="other@example.com", full_name="Other One")
    page = client.post(reverse("hackathon_manage_student_add", args=[slug]), {"d-f_name": "New", "d-f_email": "other@example.com", "d-f_student_id": "2300099999", "t-team": ""})
    assert page.status_code == 200 and b"These details belong to different people: the KL ID to" in page.content
    # A KL ID already on the portal reuses that profile; a new email is kept as a contact address.
    page = client.post(reverse("hackathon_manage_student_add", args=[slug]), {"d-f_name": "New", "d-f_email": "new@example.com", "d-f_student_id": "2300099999", "t-team": ""})
    taken = Person.objects.get(student_id="2300099999")
    assert page.status_code == 302 and taken.email == "taken@example.com" and taken.contact_email == "new@example.com"
    assert not Person.objects.filter(email="new@example.com").exists()
    # Faculty with an employee ID someone already has (in other capitals): adding uses that person, editing is refused.
    page = client.post(reverse("hackathon_manage_faculty_add", args=[slug]), {"d-f_name": "Dr. X", "d-f_email": "x@example.com", "d-f_employee_id": "klf77", "a-is_active": "on"}, follow=True)
    assert b"was already on the portal, so that account was added here" in page.content
    assert taken.jobs.judges().filter(event=event).exists() and not Person.objects.filter(email="x@example.com").exists()
    role, _ = give_job(event, make_person(email="y@example.com", full_name="Dr. Y", employee_id="KLF78"), "judge")
    page = client.post(reverse("hackathon_manage_faculty_edit", args=[slug, role.pk]), {"d-f_name": "Dr. Y", "d-f_email": "y@example.com", "d-f_employee_id": "klf77", "a-is_active": "on"})
    assert page.status_code == 200 and b"Someone already uses this Employee ID" in page.content
    # Rooms and teams with names already used (in other capitals).
    Room.objects.create(event=event, name="R206")
    page = client.post(reverse("hackathon_manage_room_add", args=[slug]), {"name": "r206"})
    assert b"There is already a room R206 in this hackathon." in page.content
    Team.objects.create(event=event, name="Rocket")
    page = client.post(reverse("hackathon_manage_team_add", args=[slug]), {"name": "ROCKET", "project_title": "", "project_description": "", "room": "", "mentor": "", "mentor_name": ""})
    assert b"Another team already has this name." in page.content
    # Faculty self-registration twice at once: no 500.
    student = make_person(email="stu2@example.com")
    register(event=event, person=student)
    client.force_login(student)
    data = {"full_name": "Sita", "employee_id": "E55", "department": "CSE", "designation": "AP", "phone": "9000000000"}
    assert client.post(reverse("faculty_register"), data).status_code == 302
    assert client.post(reverse("faculty_register"), data).status_code in (200, 302)
