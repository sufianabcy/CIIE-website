"""Who may do what at an event: jobs, their switches, and the one place that every page asks."""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.utils import timezone

from access.models import EventJob
from access.parts import FOLLOWS, GROUPS, ORGANISER_PARTS, RUN_EVENT, VOLUNTEER_PARTS, parts_of
from access.rules import ACTIONS, Rights, can, must
from access.selectors import event_for, events_where
from access.services import change_job, give_job, remove_job
from events.models import Event

Job = EventJob.Job


@pytest.fixture
def hack(make_event):
    return make_event(title="Hack", slug="hack", kind=Event.Kind.HACKATHON)


@pytest.fixture
def admin(make_person):
    person = make_person(full_name="Admin")
    person.groups.add(Group.objects.get(name="Admin"))
    return person


@pytest.fixture
def teacher(make_person):
    return make_person(full_name="Dr. Teacher", kind="faculty")


# --- The list of parts ----------------------------------------------------------------------------


def test_every_organiser_switch_is_on_the_page_once():
    grouped = [name for _, names in GROUPS for name in names]
    assert sorted(grouped) == sorted(ORGANISER_PARTS)


def test_no_switch_shows_a_volunteer_any_marks():
    about_marks = {name for name in ORGANISER_PARTS if "marks" in name} | {"publish", "download"}
    assert not about_marks & set(VOLUNTEER_PARTS)
    assert not set(FOLLOWS) & set(ORGANISER_PARTS) and set(FOLLOWS.values()) <= set(ORGANISER_PARTS)


# --- Asking ---------------------------------------------------------------------------------------


def test_an_organiser_may_do_what_is_switched_on_at_their_event_only(make_person, hack, make_event):
    person, other = make_person(), make_event()
    row, _ = give_job(hack, person, Job.ORGANISER, switches={"edit_teams": True, "publish": False})
    assert can(person, RUN_EVENT, hack) and can(person, "edit_teams", hack)
    assert not can(person, "publish", hack)
    assert not can(person, RUN_EVENT, other) and not can(person, "edit_teams", other)
    must(person, "edit_teams", hack)
    with pytest.raises(PermissionDenied):
        must(person, "publish", hack)

    change_job(row, switches={"publish": True, "edit_teams": False})
    assert can(person, "publish", hack) and not can(person, "edit_teams", hack)
    change_job(row, is_active=False)
    assert not can(person, RUN_EVENT, hack) and not can(person, "publish", hack)


def test_an_admin_may_do_everything_and_a_visitor_nothing(admin, make_person, hack):
    rights = Rights(admin, hack)
    assert all(rights.can(action) and rights.can_everywhere(action) for action in ACTIONS)
    for person in (AnonymousUser(), make_person(), make_person(kind="faculty")):
        assert not any(can(person, action, hack) for action in ACTIONS)


def test_judges_and_mentors_get_no_organiser_rights(teacher, hack):
    give_job(hack, teacher, Job.JUDGE, switches={"see_marks": True})
    give_job(hack, teacher, Job.MENTOR)
    assert not any(can(teacher, action, hack) for action in ACTIONS)


def test_a_misspelt_action_is_an_error_not_a_no(admin, hack):
    with pytest.raises(ValueError, match="edit_team"):
        can(admin, "edit_team", hack)
    with pytest.raises(ValueError):
        events_where(admin, "edit_team")


def test_a_volunteer_never_sees_marks_whatever_is_stored(make_person, hack):
    person = make_person()
    row, _ = give_job(hack, person, Job.VOLUNTEER, switches={"see_marks": True, "change_marks": True})
    assert set(row.parts) == set(VOLUNTEER_PARTS)
    EventJob.objects.filter(pk=row.pk).update(parts=[*ORGANISER_PARTS, *VOLUNTEER_PARTS])  # as if typed in the SQL console
    rights = Rights(person, hack)
    assert rights.can("take_attendance") and rights.can("see_progress")
    assert not any(rights.can(action) for action in ACTIONS - set(VOLUNTEER_PARTS))


def test_an_organisers_attendance_switch_covers_faculty_too(make_person, hack):
    """Volunteers have finer switches than organisers: theirs come with the organiser's bigger ones."""
    person = make_person()
    row, _ = give_job(hack, person, Job.ORGANISER)
    assert can(person, "judge_attendance", hack) and can(person, "see_progress", hack)
    change_job(row, switches={"take_attendance": False, "see_floors": False})
    assert not can(person, "judge_attendance", hack) and not can(person, "see_progress", hack)


def test_a_volunteer_helps_in_their_rooms_an_organiser_everywhere(make_person, hack):
    volunteer, organiser = make_person(), make_person()
    give_job(hack, volunteer, Job.VOLUNTEER)
    row, _ = give_job(hack, organiser, Job.ORGANISER)
    assert Rights(volunteer, hack).can("take_attendance") and not Rights(volunteer, hack).can_everywhere("take_attendance")
    assert Rights(organiser, hack).can_everywhere("take_attendance")
    # An organiser without that switch, who also volunteers, is a volunteer for it.
    change_job(row, switches={"take_attendance": False})
    give_job(hack, organiser, Job.VOLUNTEER)
    rights = Rights(organiser, hack)
    assert rights.can("take_attendance") and not rights.can_everywhere("take_attendance")


def test_a_volunteers_job_ends_a_few_hours_after_the_event(make_person, make_event):
    person, now = make_person(), timezone.now()
    just_over = make_event(starts_at=now - timedelta(hours=8), ends_at=now - timedelta(hours=5))
    long_over = make_event(starts_at=now - timedelta(hours=12), ends_at=now - timedelta(hours=7))
    hackathon = make_event(starts_at=now - timedelta(days=3), ends_at=now - timedelta(days=2), kind=Event.Kind.HACKATHON)
    for event in (just_over, long_over, hackathon):
        give_job(event, person, Job.VOLUNTEER)
    assert [can(person, "take_attendance", event) for event in (just_over, long_over, hackathon)] == [True, False, True]
    give_job(long_over, person, Job.ORGANISER)
    assert can(person, "take_attendance", long_over)  # organisers write the report afterwards


def test_the_list_of_events_agrees_with_the_answer_for_each_event(admin, make_person, teacher, make_event, hack):
    now = timezone.now()
    events = [hack, make_event(), make_event(starts_at=now - timedelta(days=2), ends_at=now - timedelta(days=1))]
    people = [admin, teacher, make_person(), make_person(), make_person(), AnonymousUser()]
    give_job(hack, teacher, Job.JUDGE)
    for event in events:
        give_job(event, people[2], Job.VOLUNTEER)
        give_job(event, people[3], Job.ORGANISER, switches={"take_attendance": False, "publish": True})
    give_job(hack, people[3], Job.VOLUNTEER, switches={"see_floors": False})
    change_job(give_job(hack, people[4], Job.ORGANISER)[0], is_active=False)
    for person in people:
        for action in ACTIONS:
            expected = {event.pk for event in events if can(person, action, event)}
            assert set(events_where(person, action).values_list("pk", flat=True)) == expected, (person, action)


def test_a_page_for_organisers_is_refused_to_others(make_person, hack, make_event):
    person = make_person()
    give_job(hack, person, Job.ORGANISER)
    assert event_for(person, "hack", "edit_teams") == hack
    assert event_for(person, "hack", kind=Event.Kind.HACKATHON) == hack
    with pytest.raises(PermissionDenied):
        event_for(make_person(), "hack")
    with pytest.raises(Http404):
        event_for(person, "nothing-here")
    with pytest.raises(Http404):
        event_for(person, "hack", kind=Event.Kind.NORMAL)


# --- Giving, changing and taking away -------------------------------------------------------------


def test_a_student_organiser_starts_without_the_marks(make_person, teacher, hack):
    student = make_person()
    give_job(hack, student, Job.ORGANISER)
    give_job(hack, teacher, Job.ORGANISER)
    assert not can(student, "see_marks", hack) and can(teacher, "see_marks", hack)
    # An admin can switch it on for one person at one event, and giving the job again doesn't switch it off.
    give_job(hack, student, Job.ORGANISER, switches={"see_marks": True})
    give_job(hack, student, Job.ORGANISER)
    assert can(student, "see_marks", hack)


def test_nobody_gets_the_same_job_twice(make_person, admin, hack):
    person = make_person()
    row, created = give_job(hack, person, Job.VOLUNTEER, extra={"Shift": "Morning"}, by=admin)
    assert created and row.given_by == admin
    change_job(row, is_active=False, switches={"see_floors": False})
    again, created = give_job(hack, person, Job.VOLUNTEER, extra={"T-shirt": "M"})
    assert again == row and not created
    row.refresh_from_db()
    assert row.is_active and "see_floors" not in row.parts and row.extra == {"Shift": "Morning", "T-shirt": "M"}
    assert row.given_by == admin
    give_job(hack, person, Job.ORGANISER)  # another job is another row
    assert person.jobs.count() == 2


def test_a_judge_who_was_switched_off_stays_off_when_a_list_names_them_again(teacher, hack):
    row, _ = give_job(hack, teacher, Job.JUDGE)
    change_job(row, is_active=False)
    give_job(hack, teacher, Job.JUDGE, extra={"Cabin": "C-101"})
    row.refresh_from_db()
    assert not row.is_active and row.extra == {"Cabin": "C-101"}


def test_judges_and_mentors_are_faculty(make_person, hack):
    judge, mentor, organiser = make_person(), make_person(), make_person()
    give_job(hack, judge, Job.JUDGE)
    give_job(hack, mentor, Job.MENTOR)
    give_job(hack, organiser, Job.ORGANISER)
    for person, faculty in ((judge, True), (mentor, True), (organiser, False)):
        person.refresh_from_db()
        assert person.is_faculty == faculty and (person.kind == "faculty") == faculty


def test_the_history_keeps_every_change_and_the_removal(make_person, hack):
    row, _ = give_job(hack, make_person(), Job.VOLUNTEER)
    pk = row.pk
    change_job(row, switches={"see_floors": False})
    change_job(row)  # nothing changed, nothing noted
    remove_job(row)
    history = list(EventJob.pgh_event_model.objects.filter(pgh_obj_id=pk).order_by("pgh_id").values_list("pgh_label", flat=True))
    assert history == ["insert", "update", "delete"]


def test_parts_that_need_teams_are_left_out_at_other_events(hack, make_event):
    assert list(parts_of(Job.ORGANISER, hack)) == list(ORGANISER_PARTS)
    assert list(parts_of(Job.ORGANISER, make_event())) == ["edit_event", "give_jobs", "download", "take_attendance"]
    assert list(parts_of(Job.VOLUNTEER, make_event())) == ["take_attendance"]
    assert parts_of(Job.JUDGE, hack) == {}


# --- Where it stands ------------------------------------------------------------------------------


def test_access_depends_on_no_feature():
    """Every feature asks this app, so it must not need any of them."""
    features = ("hackathon", "registrations", "checkin", "results")
    for file in (Path(settings.BASE_DIR) / "access").glob("*.py"):
        assert not re.search(rf"^\s*(from|import) ({'|'.join(features)})\b", file.read_text(), re.M), file.name
