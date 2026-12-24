"""Admins can remove every student and team of a hackathon; faculty, rounds and the rubric stay."""

from django.urls import reverse

from access.services import give_job
from hackathon.models import Assignment, Criterion, Round, Score
from people.models import Person
from registrations.models import Registration
from registrations.services import register
from teams.models import Room, Team, TeamMember
from tests.test_final_marks import marked  # noqa: F401


def url(event):
    return reverse("hackathon_manage_students_clear", args=[event.slug])


def test_needs_the_phrase(client, marked, admin_user):
    event = marked["event"]
    client.force_login(admin_user)
    assert b"REMOVE ALL" in client.get(url(event)).content
    client.post(url(event), {"confirm": "yes"})
    assert Team.objects.filter(event=event).count() == 2


def test_an_organiser_is_refused(client, marked, organiser):
    event = marked["event"]
    give_job(event, organiser, "organiser")
    client.force_login(organiser)
    assert client.get(url(event)).status_code == 403
    assert client.post(url(event), {"confirm": "REMOVE ALL"}).status_code == 403
    assert Team.objects.filter(event=event).count() == 2


def test_clears_only_this_hackathon(client, marked, admin_user, make_event):
    event = marked["event"]
    other = make_event(title="Other Hack", kind=event.kind_id)
    shared = Person.objects.get(student_id="2500010001")
    reg, _ = register(event=other, person=shared)
    team = Team.objects.create(event=other, name="Keep", number="1")
    TeamMember.objects.create(team=team, registration=reg, is_leader=True)
    faculty, rounds, criteria = (event.jobs.judges().count(), Round.objects.filter(event=event).count(),
                                 Criterion.objects.filter(round__event=event).count())
    client.force_login(admin_user)
    response = client.post(url(event), {"confirm": "remove all"})
    assert response.status_code == 302
    assert not Team.objects.filter(event=event).exists()
    assert not Registration.objects.filter(event=event).exists()
    assert not Assignment.objects.filter(round__event=event).exists()
    assert not Score.objects.filter(criterion__round__event=event).exists()
    assert (event.jobs.judges().count(), Round.objects.filter(event=event).count(),
            Criterion.objects.filter(round__event=event).count()) == (faculty, rounds, criteria)
    assert Room.objects.filter(event=event).count() == 1
    assert Person.objects.filter(pk=shared.pk).exists()
    assert not Person.objects.filter(student_id="2500010002").exists()
    assert Team.objects.filter(event=other).count() == 1
    assert Registration.objects.filter(event=other).count() == 1
    assert Person.objects.filter(employee_id="KLF0001").exists()


def test_button_on_students_tab_for_admins(client, marked, admin_user):
    client.force_login(admin_user)
    page = client.get(reverse("hackathon_manage_students", args=[marked["event"].slug]))
    assert b"Remove all students and teams" in page.content


def test_remove_all_allocations(client, marked, admin_user):
    from hackathon.models import Assignment

    event = marked["event"]
    clear = reverse("hackathon_manage_allocations_clear", args=[event.slug])
    total = Assignment.objects.filter(round__event=event).count()
    assert total > 0
    client.force_login(admin_user)
    assert b"Remove all allocations" in client.get(reverse("hackathon_manage_allocations", args=[event.slug])).content
    client.post(clear, {"confirm": "nope", "include_marked": "1"})
    assert Assignment.objects.filter(round__event=event).count() == total
    client.post(clear, {"confirm": "REMOVE ALL"})  # every allocation here has marks, so none go
    assert Assignment.objects.filter(round__event=event).count() == total
    client.post(clear, {"confirm": "REMOVE ALL", "include_marked": "1"})
    assert not Assignment.objects.filter(round__event=event).exists()
    assert Team.objects.filter(event=event).count() == 2
    assert event.jobs.judges().count() == 2
