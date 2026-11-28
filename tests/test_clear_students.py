"""Admins can remove every student and team of a hackathon; faculty, rounds and the rubric stay."""

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from hackathon.models import Assignment, Criterion, EventFaculty, Room, Round, Score, Team, TeamMember
from people.models import Person
from registrations.models import Registration
from registrations.services import register
from tests.test_final_marks import marked  # noqa: F401


@pytest.fixture
def admin(make_person):
    person = make_person(full_name="Admin Example", is_staff=True)
    person.groups.add(Group.objects.get(name="Admin"))
    return person


def url(event):
    return reverse("hackathon_manage_students_clear", args=[event.slug])


def test_needs_the_phrase(client, marked, admin):
    event = marked["event"]
    client.force_login(admin)
    assert b"REMOVE ALL" in client.get(url(event)).content
    client.post(url(event), {"confirm": "yes"})
    assert Team.objects.filter(event=event).count() == 2


def test_non_admin_is_refused(client, marked, make_person):
    event = marked["event"]
    coordinator = make_person(full_name="Coordinator", is_staff=True)
    event.coordinators.add(coordinator)
    client.force_login(coordinator)
    assert client.get(url(event)).status_code == 403
    assert client.post(url(event), {"confirm": "REMOVE ALL"}).status_code == 403
    assert Team.objects.filter(event=event).count() == 2


def test_clears_only_this_hackathon(client, marked, admin, make_event):
    event = marked["event"]
    other = make_event(title="Other Hack", kind=event.kind)
    shared = Person.objects.get(student_id="2500010001")
    reg, _ = register(event=other, person=shared)
    team = Team.objects.create(event=other, name="Keep", number="1")
    TeamMember.objects.create(team=team, registration=reg, is_leader=True)
    faculty, rounds, criteria = (EventFaculty.objects.filter(event=event).count(), Round.objects.filter(event=event).count(),
                                 Criterion.objects.filter(round__event=event).count())
    client.force_login(admin)
    response = client.post(url(event), {"confirm": "remove all"})
    assert response.status_code == 302
    assert not Team.objects.filter(event=event).exists()
    assert not Registration.objects.filter(event=event).exists()
    assert not Assignment.objects.filter(round__event=event).exists()
    assert not Score.objects.filter(criterion__round__event=event).exists()
    assert (EventFaculty.objects.filter(event=event).count(), Round.objects.filter(event=event).count(),
            Criterion.objects.filter(round__event=event).count()) == (faculty, rounds, criteria)
    assert Room.objects.filter(event=event).count() == 1
    assert Person.objects.filter(pk=shared.pk).exists()
    assert not Person.objects.filter(student_id="2500010002").exists()
    assert Team.objects.filter(event=other).count() == 1
    assert Registration.objects.filter(event=other).count() == 1
    assert Person.objects.filter(employee_id="KLF0001").exists()


def test_button_on_students_tab_for_admins(client, marked, admin):
    client.force_login(admin)
    page = client.get(reverse("hackathon_manage_students", args=[marked["event"].slug]))
    assert b"Remove all students and teams" in page.content


def test_remove_all_allocations(client, marked, admin):
    from hackathon.models import Assignment

    event = marked["event"]
    clear = reverse("hackathon_manage_allocations_clear", args=[event.slug])
    total = Assignment.objects.filter(round__event=event).count()
    assert total > 0
    client.force_login(admin)
    assert b"Remove all allocations" in client.get(reverse("hackathon_manage_allocations", args=[event.slug])).content
    client.post(clear, {"confirm": "nope", "include_marked": "1"})
    assert Assignment.objects.filter(round__event=event).count() == total
    client.post(clear, {"confirm": "REMOVE ALL"})  # every allocation here has marks, so none go
    assert Assignment.objects.filter(round__event=event).count() == total
    client.post(clear, {"confirm": "REMOVE ALL", "include_marked": "1"})
    assert not Assignment.objects.filter(round__event=event).exists()
    assert Team.objects.filter(event=event).count() == 2
    assert EventFaculty.objects.filter(event=event).count() == 2
