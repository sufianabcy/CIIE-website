"""People keep their work when the list of jobs takes the place of the old tables, and events keep what they have when each
gets its own blocks: the database is taken back to how the version before had it, filled in the old way, and brought forward
again."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from access.models import EventJob
from access.rules import ACTIONS, Rights
from events.models import Event
from hackathon.models import Assignment, Attendance
from people.models import Person

BEFORE = {"events": "0006_students_form_teams", "hackathon": "0020_star_ratings", "people": "0005_designation_and_constants"}
OLD_TABLES = [
    "hackathon_eventfaculty", "hackathon_eventfacultyevent", "hackathon_supervisor", "hackathon_supervisorevent",
    "hackathon_volunteer", "hackathon_volunteerevent", "hackathon_volunteer_rooms",
    "events_event_coordinators", "events_event_door_team",
]
# What a supervisor could do who was just added: look around, and what their switches allowed from the start.
SUPERVISOR = {"run_event", "see_marks", "edit_teams", "edit_allocations", "edit_rounds", "download", "see_floors", "see_progress",
              "take_attendance", "judge_attendance"}
VOLUNTEER = {"take_attendance", "judge_attendance", "see_progress", "see_floors"}


class OldPortal:
    """The tables as they were, with short ways to fill them."""

    def __init__(self):
        executor = MigrationExecutor(connection)
        executor.migrate([("access", None), *BEFORE.items()])
        others = [node for node in executor.loader.graph.leaf_nodes() if node[0] not in ("access", *BEFORE)]
        self.apps = executor.loader.project_state([*others, *BEFORE.items()]).apps
        self.people = 0

    def table(self, name):
        return self.apps.get_model(name).objects

    def person(self, name="", **kwargs):
        self.people += 1
        return self.table("people.Person").create(full_name=name or f"Person {self.people}", email=f"old{self.people}@example.com", **kwargs)

    def event(self, title, **kwargs):
        now = timezone.now()
        return self.table("events.Event").create(
            title=title, slug=title.lower(), **{"starts_at": now, "ends_at": now + timedelta(days=1), "status": "published", **kwargs})

    def hackathon(self, title="Hack"):
        return self.event(title, kind="hackathon")

    def move(self):
        """What the next deploy does."""
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.fixture
def old(transactional_db):
    try:
        portal = OldPortal()
        yield portal
    finally:
        OldPortal.move(None)
        with connection.cursor() as cursor:
            cursor.execute(f"TRUNCATE {', '.join(OLD_TABLES)}")


def test_judges_keep_their_teams_and_attendance(old):
    hack = old.hackathon()
    asha, bala = old.person("Dr. Asha", kind="faculty"), old.person("Dr. Bala", kind="faculty")
    old.table("hackathon.EventFaculty").create(event=old.hackathon("Earlier"), person=bala)
    first = old.table("hackathon.EventFaculty").create(event=hack, person=asha, extra={"Cabin": "C-101"})
    second = old.table("hackathon.EventFaculty").create(event=hack, person=bala, is_active=False)
    round_ = old.table("hackathon.Round").create(event=hack, name="Round 1", position=1)
    team = old.table("hackathon.Team").create(event=hack, name="Alpha")
    old.table("hackathon.Assignment").create(round=round_, faculty=second, team=team)
    old.table("hackathon.Attendance").create(round=round_, faculty=first, present=True, marked_by=asha)

    old.move()

    rows = EventJob.objects.filter(event_id=hack.pk).order_by("pk")
    assert list(rows.values_list("pk", "job", "person__full_name", "is_active", "extra", "created_at")) == [
        (first.pk, "judge", "Dr. Asha", True, {"Cabin": "C-101"}, first.created_at),
        (second.pk, "judge", "Dr. Bala", False, {}, second.created_at)]
    assert Assignment.objects.get().faculty.person.full_name == "Dr. Bala"
    assert Attendance.objects.get().faculty.person.full_name == "Dr. Asha"
    # Someone new gets an id that the old table never gave out, even if the version before runs again for a while.
    assert EventJob.objects.create(event_id=hack.pk, person_id=asha.pk, job="mentor").pk > second.pk + 500


def may_do(person, event) -> set:
    """Everything they may do there now."""
    rights = Rights(Person.objects.get(pk=person.pk), Event.objects.get(pk=event.pk))
    return {action for action in ACTIONS if rights.can(action)}


def test_supervisors_and_coordinators_keep_their_rights(old):
    hack, talk = old.hackathon(), old.event("Talk")
    was_a_hackathon = old.event("Workshop")
    supervisors = old.table("hackathon.Supervisor")
    plain, picked, switched_off, both, both_off, coordinator, elsewhere = [old.person() for _ in range(7)]
    supervisors.create(event=hack, person=plain, extra={"Cabin": "C-101"})
    supervisors.create(event=hack, person=picked, kind="student", can_view_marks=False, can_edit_teams=False, can_edit_allocations=False,
                       can_edit_rounds=False, can_download=False, can_view_floors=False, can_change_marks=True, can_add_faculty=True)
    supervisors.create(event=hack, person=switched_off, is_active=False)
    supervisors.create(event=hack, person=both, can_view_marks=False, can_publish=True)
    supervisors.create(event=hack, person=both_off, can_view_marks=False, is_active=False)
    supervisors.create(event=was_a_hackathon, person=elsewhere)
    hack.coordinators.add(both, both_off, coordinator)
    talk.coordinators.add(coordinator)

    old.move()

    assert may_do(plain, hack) == SUPERVISOR
    assert may_do(picked, hack) == {"run_event", "take_attendance", "judge_attendance", "change_marks", "add_judges"}
    assert may_do(switched_off, hack) == set()
    assert may_do(both, hack) == SUPERVISOR - {"see_marks"} | {"publish", "edit_event"}  # their own switches still count
    assert may_do(both_off, hack) == may_do(coordinator, hack) == SUPERVISOR | {"edit_event"}
    assert may_do(coordinator, talk) == SUPERVISOR | {"edit_event", "give_jobs"}  # they could share the link for the door
    assert may_do(elsewhere, was_a_hackathon) == set()
    assert may_do(plain, talk) == set()
    assert EventJob.objects.get(person_id=plain.pk).extra == {"Cabin": "C-101"}


def test_volunteers_keep_their_rooms_and_the_door_team_its_door(old):
    hack, talk = old.hackathon(), old.event("Talk")
    over = old.event("Over", starts_at=timezone.now() - timedelta(hours=9), ends_at=timezone.now() - timedelta(hours=7))
    volunteers = old.table("hackathon.Volunteer")
    first_room, second_room = [old.table("hackathon.Room").create(event=hack, name=name) for name in ("L501", "L502")]
    vani, ravi, away, dana = [old.person() for _ in range(4)]
    volunteers.create(event=hack, person=vani).rooms.set([first_room, second_room])
    volunteers.create(event=hack, person=ravi, can_faculty_attendance=False, can_view_progress=False).rooms.set([second_room])
    volunteers.create(event=hack, person=away, is_active=False)
    for event in (talk, over, hack):
        event.door_team.add(dana)
    hack.door_team.add(vani)

    old.move()

    assert may_do(vani, hack) == VOLUNTEER
    assert may_do(ravi, hack) == {"take_attendance", "see_floors"}
    assert may_do(away, hack) == set()
    rooms = {row.person_id: [room.name for room in row.rooms.all()] for row in EventJob.objects.volunteers().filter(event_id=hack.pk)}
    assert rooms == {vani.pk: ["L501", "L502"], ravi.pk: ["L502"], away.pk: [], dana.pk: []}
    assert may_do(dana, talk) == {"take_attendance"}
    assert may_do(dana, over) == set()  # as before, until six hours after the end
    assert may_do(dana, hack) == set()  # hackathons have no door


def test_whoever_mentors_a_team_has_the_mentors_job(old):
    hack, was_a_hackathon = old.hackathon(), old.event("Workshop")
    asha, bala = old.person("Dr. Asha", kind="faculty"), old.person("Dr. Bala", kind="faculty")
    old.table("hackathon.EventFaculty").create(event=hack, person=asha)
    for event, name, mentor in ((hack, "Alpha", asha), (hack, "Beta", asha), (hack, "Gamma", None), (was_a_hackathon, "Delta", bala)):
        old.table("hackathon.Team").create(event=event, name=name, mentor=mentor, mentor_name="" if mentor else "Prof. Outside")

    old.move()

    assert set(EventJob.objects.values_list("event_id", "person_id", "job", "is_active")) == {
        (hack.pk, asha.pk, "judge", True), (hack.pk, asha.pk, "mentor", True), (was_a_hackathon.pk, bala.pk, "mentor", False)}


def test_only_admins_stay_staff_and_everyone_in_the_faculty_group_is_faculty(old):
    groups = {name: Group.objects.get_or_create(name=name)[0].pk for name in ("Admin", "Coordinator", "Faculty")}
    root, admin, coordinator = old.person(is_staff=True, is_superuser=True), old.person(is_staff=True), old.person(is_staff=True)
    lecturer = old.person()
    for person, group in ((admin, "Admin"), (coordinator, "Coordinator"), (lecturer, "Faculty")):
        person.groups.add(groups[group])

    old.move()

    now = {person.pk: person for person in Person.objects.all()}
    assert [now[person.pk].is_staff for person in (root, admin, coordinator)] == [True, True, False]
    assert now[lecturer.pk].is_faculty and not now[coordinator.pk].is_faculty


def test_a_new_portal_has_nobody_to_move(old):
    old.move()
    assert not EventJob.objects.exists()


def test_every_event_gets_the_blocks_of_its_kind(old):
    hack, talk = old.hackathon(), old.event("Talk")
    old.move()
    hack, talk = Event.objects.get(pk=hack.pk), Event.objects.get(pk=talk.pk)
    assert hack.kind.name == "Hackathon" and hack.has("rooms") and not hack.has("pass")
    assert talk.kind.name == "Event" and talk.has("pass") and not talk.has("teams")
