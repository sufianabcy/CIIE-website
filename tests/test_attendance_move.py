"""Everybody who was ticked at the door, or marked in a classroom, before there was one way to note who came is on the new lists:
the database is taken back to the version before, filled in the old way, and brought forward again."""

from datetime import timedelta

import pytest
from django.utils import timezone

from attendance.models import AttendanceList, ChangeRequest, Presence
from attendance.selectors import how_many
from attendance.services import list_to_tick, make_links, note
from events.models import Event
from people.models import Person
from registrations.models import Registration
from teams.models import Room
from tests.old_portal import OldPortal, old_portal

BEFORE = {"attendance": None, "checkin": "0004_ticked_on_the_list", "hackathon": "0024_no_place_no_team", "teams": None}
OLD_TABLES = [
    "checkin_checkin", "checkin_checkinevent",
    "hackathon_attendancesession", "hackathon_attendancesessionevent", "hackathon_sessionmark",
    "hackathon_attendancerequest", "hackathon_attendancerequestevent",
]
NOW = timezone.now().replace(microsecond=0)


def ago(minutes):
    return NOW - timedelta(minutes=minutes)


class WithoutLists(OldPortal):
    def event(self, title, kind="hackathon"):
        kind = self.table("events.EventKind").get(slug=kind)
        return self.table("events.Event").create(title=title, slug=title.lower(), kind=kind, starts_at=ago(60), ends_at=ago(-60), status="published")

    def place(self, event, name):
        """Their place at the event."""
        return self.table("registrations.Registration").create(event=event, person=self.person(name))

    def check_in(self, place, by, minutes, undone=None, **kwargs):
        """Let in some minutes ago; `undone` is when that was taken back."""
        taken_back = {"undone_at": ago(undone), "undone_by": by, "undo_reason": "Wrong person"} if undone else {}
        return self.table("checkin.CheckIn").create(
            registration=place, event=place.event, checked_in_by=by, checked_in_at=ago(minutes), recorded_at=ago(minutes),
            **{"method": "scan", "gate": "Gate 1", **kwargs, **taken_back})


@pytest.fixture
def old(transactional_db):
    with old_portal(WithoutLists, BEFORE, OLD_TABLES) as portal:
        yield portal


def steps(presence) -> list:
    """The history of one person on one list, oldest first: here or not, how, and when."""
    return list(presence.events.order_by("at", "pgh_id").values_list("is_here", "how", "at"))


def test_whoever_was_let_in_at_the_door_is_on_the_list_of_the_event(old):
    talk, by = old.event("Talk", kind="normal"), old.person("Door Person")
    scanned, walked_in, taken_back, twice, never = [old.place(talk, name) for name in ("Asha", "Bala", "Chitra", "Dev", "Esha")]
    old.check_in(scanned, by, 50)
    old.check_in(walked_in, by, 40, method="walk_in", gate="", note="Paid at the desk")
    old.check_in(taken_back, by, 30, undone=20)
    old.check_in(twice, by, 45, undone=44)
    old.check_in(twice, by, 43, method="search", gate="Gate 2")

    old.move()

    event = Event.objects.get(pk=talk.pk)
    on = AttendanceList.objects.get()
    assert (on.event, on.name, on.room, on.opens_at) == (event, "", None, None) and list_to_tick(event) == on
    assert how_many(on) == {"here": 3, "total": 5}
    rows = {row.registration.person.full_name: row for row in Presence.objects.select_related("registration__person")}
    assert {name: (row.is_here, row.how, row.gate, row.note, row.at) for name, row in rows.items()} == {
        "Asha": (True, "scan", "Gate 1", "", ago(50)),
        "Bala": (True, "walk_in", "", "Paid at the desk", ago(40)),
        "Chitra": (False, "list", "", "Wrong person", ago(20)),
        "Dev": (True, "search", "Gate 2", "", ago(43)),
    }
    assert {row.by.full_name for row in rows.values()} == {"Door Person"}
    # Nothing of what happened before is lost.
    assert steps(rows["Asha"]) == [(True, "scan", ago(50))]
    assert steps(rows["Chitra"]) == [(True, "scan", ago(30)), (False, "list", ago(20))]
    assert steps(rows["Dev"]) == [(True, "scan", ago(45)), (False, "list", ago(44)), (True, "search", ago(43))]
    # And the list goes on from there.
    note(on, Registration.objects.get(pk=never.pk), True, by=Person.objects.get(pk=by.pk))
    assert how_many(on) == {"here": 4, "total": 5}


def test_a_classroom_keeps_its_links_its_marks_and_its_requests(old):
    hack, admin, taker = old.event("Hack"), old.person("Admin"), old.person("Taker")
    room = old.table("hackathon.Room").create(event=hack, name="L502")
    team = old.table("hackathon.Team").create(event=hack, name="Alpha", number="1", room=room)
    here, absent = [old.place(hack, name) for name in ("Asha", "Bala")]
    session = old.table("hackathon.AttendanceSession").create(
        event=hack, room=room, name="Morning check", token="a-link-somebody-has", opens_at=ago(50), expires_at=ago(5), created_by=admin)
    for place, present, source in ((here, True, "link"), (absent, False, "correction")):
        old.table("hackathon.SessionMark").create(
            session=session, registration=place, team=team, present=present, source=source, marked_by=taker, marked_at=ago(40))
    ask = old.table("hackathon.AttendanceRequest").create
    ask(session=session, registration=absent, kind="late", note="Came at 10:20", requested_by=taker, requested_at=ago(30))
    ask(session=session, registration=here, kind="details", want_present=False, requested_by=taker, requested_at=ago(29),
        status="rejected", decided_by=admin, decided_at=ago(25), decision_note="Fine as it is")

    old.move()

    on = AttendanceList.objects.get()
    assert (on.pk, on.name, on.room.name, on.token) == (session.pk, "Morning check", "L502", "a-link-somebody-has")
    assert (on.opens_at, on.closes_at, on.created_by.full_name, on.is_final()) == (ago(50), ago(5), "Admin", True)
    assert list(on.presences.order_by("pk").values_list("registration__person__full_name", "is_here", "how", "team__name", "by__full_name", "at")) == [
        ("Asha", True, "link", "Alpha", "Taker", ago(40)), ("Bala", False, "correction", "Alpha", "Taker", ago(40))]
    waiting, decided = ChangeRequest.objects.order_by("pk")
    assert (waiting.registration_id, waiting.kind, waiting.want_here, waiting.note, waiting.status) == (absent.pk, "late", True, "Came at 10:20", "pending")
    assert (decided.want_here, decided.status, decided.decided_by.full_name, decided.decided_at, decided.decision_note) == (
        False, "rejected", "Admin", ago(25), "Fine as it is")
    # A new link gets an id that the old table never gave out, even if the version before runs again for a while.
    [new] = make_links(on.event, [Room.objects.get(pk=room.pk)], "After lunch", timezone.now(), 30, by=Person.objects.get(pk=admin.pk))
    assert new.pk > session.pk + 900


def test_a_new_portal_has_no_ticks_to_move(old):
    old.move()
    assert not AttendanceList.objects.exists() and not Presence.objects.exists()
