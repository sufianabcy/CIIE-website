"""Whoever was ticked at the door or marked in a classroom until now is on the new lists.

A classroom's session keeps its id, because the address of its page has it. All check-ins of an event go on one list. Someone
who was ticked and unticked more than once has one row there, and the steps before it are in the change history."""

from django.db import migrations

CLASSROOM_LISTS = """
INSERT INTO attendance_attendancelist (id, event_id, name, room_id, token, opens_at, closes_at, created_by_id, created_at)
SELECT id, event_id, name, room_id, token, opens_at, expires_at, created_by_id, created_at FROM hackathon_attendancesession ORDER BY id
"""
# New lists start well after those ids, so that they never meet one that an older version of the portal gave out.
NEXT_ID = """
SELECT setval(pg_get_serial_sequence('attendance_attendancelist', 'id'), MAX(id) + 1000)
FROM attendance_attendancelist HAVING MAX(id) IS NOT NULL
"""
CLASSROOM_MARKS = """
INSERT INTO attendance_presence (list_id, registration_id, team_id, is_here, how, by_id, at, gate, note)
SELECT session_id, registration_id, team_id, present, source, marked_by_id, marked_at, '', '' FROM hackathon_sessionmark ORDER BY id
"""
REQUESTS = """
INSERT INTO attendance_changerequest (
    list_id, registration_id, kind, want_here, note, requested_by_id, requested_at, status, decided_by_id, decided_at, decision_note)
SELECT session_id, registration_id, kind, want_present, note, requested_by_id, requested_at, status, decided_by_id, decided_at, decision_note
FROM hackathon_attendancerequest ORDER BY id
"""
ONE_LIST_PER_EVENT = """
INSERT INTO attendance_attendancelist (event_id, name, token, created_at)
SELECT event_id, '', replace(gen_random_uuid()::text, '-', ''), MIN(recorded_at) FROM checkin_checkin GROUP BY event_id ORDER BY event_id
"""
# The check-in that counts is the one nobody took back, or else the last one.
CHECK_INS = """
INSERT INTO attendance_presence (list_id, registration_id, is_here, how, by_id, at, gate, note)
SELECT DISTINCT ON (c.registration_id)
    l.id, c.registration_id, c.undone_at IS NULL,
    CASE WHEN c.undone_at IS NULL THEN c.method ELSE 'list' END,
    COALESCE(c.undone_by_id, c.checked_in_by_id),
    COALESCE(c.undone_at, c.checked_in_at),
    CASE WHEN c.undone_at IS NULL THEN c.gate ELSE '' END,
    CASE WHEN c.undone_at IS NULL THEN c.note ELSE c.undo_reason END
FROM checkin_checkin c JOIN attendance_attendancelist l ON l.event_id = c.event_id AND l.name = '' AND l.room_id IS NULL
ORDER BY c.registration_id, c.undone_at DESC NULLS FIRST, c.id DESC
"""
EARLIER_STEPS = """
INSERT INTO attendance_presenceevent (
    pgh_created_at, pgh_label, pgh_obj_id, id, list_id, registration_id, is_here, how, by_id, at, gate, note)
SELECT step.at, CASE WHEN step.is_here THEN 'insert' ELSE 'update' END, p.id, p.id, p.list_id, p.registration_id,
    step.is_here, step.how, step.by_id, step.at, step.gate, step.note
FROM checkin_checkin c
JOIN attendance_attendancelist l ON l.event_id = c.event_id AND l.name = '' AND l.room_id IS NULL
JOIN attendance_presence p ON p.list_id = l.id AND p.registration_id = c.registration_id
CROSS JOIN LATERAL (VALUES
    (TRUE, c.method, c.checked_in_by_id, c.checked_in_at, c.gate, c.note),
    (FALSE, 'list', c.undone_by_id, c.undone_at, '', c.undo_reason)
) AS step (is_here, how, by_id, at, gate, note)
WHERE c.undone_at IS NOT NULL AND (step.is_here OR p.is_here OR step.at <> p.at)
ORDER BY step.at
"""


class Migration(migrations.Migration):

    dependencies = [
        ("attendance", "0001_initial"),
        ("checkin", "0004_ticked_on_the_list"),
        ("hackathon", "0024_no_place_no_team"),
    ]

    operations = [migrations.RunSQL(
        [CLASSROOM_LISTS, NEXT_ID, CLASSROOM_MARKS, REQUESTS, ONE_LIST_PER_EVENT, CHECK_INS, EARLIER_STEPS], migrations.RunSQL.noop)]
