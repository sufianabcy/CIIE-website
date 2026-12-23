"""People keep their work when the list of jobs takes the place of the old tables: the database is taken back to how
the version before had it, filled in the old way, and brought forward again."""

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from access.models import EventJob
from hackathon.models import Assignment, Attendance

BEFORE = {"events": "0006_students_form_teams", "hackathon": "0020_star_ratings"}
OLD_TABLES = ["hackathon_eventfaculty", "hackathon_eventfacultyevent"]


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


def test_a_new_portal_has_nobody_to_move(old):
    old.move()
    assert not EventJob.objects.exists()
