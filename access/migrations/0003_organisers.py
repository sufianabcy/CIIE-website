"""Supervisors and coordinators have the organiser's job, with the same rights as before.

A supervisor keeps their own switches. A coordinator had no switches: they could do what a new supervisor can, and change
the event's page. At an event with no teams they also shared the link for the door, so they can give the volunteer's job.
Someone who was both kept to their supervisor's switches, while those were on. Supervisors only ever meant something at
hackathons, so the ones of an event that has been turned into another kind come over switched off."""

from django.db import migrations

SWITCHES = {
    "can_view_marks": "see_marks",
    "can_edit_teams": "edit_teams",
    "can_edit_allocations": "edit_allocations",
    "can_edit_rounds": "edit_rounds",
    "can_download": "download",
    "can_change_marks": "change_marks",
    "can_reopen_marks": "reopen_marks",
    "can_publish": "publish",
    "can_make_logins": "make_logins",
    "can_import": "import",
    "can_approve_requests": "approve_requests",
    "can_add_faculty": "add_judges",
    "can_take_attendance": "take_attendance",
    "can_view_floors": "see_floors",
    "can_email_participants": "email_people",
    "can_manage_fields": "manage_fields",
}
SWITCHED_ON = ", ".join(f"CASE WHEN old.{column} THEN '{part}' END" for column, part in SWITCHES.items())

SUPERVISORS = f"""
INSERT INTO access_eventjob (event_id, person_id, job, parts, is_active, extra, created_at)
SELECT old.event_id, old.person_id, 'organiser', to_jsonb(array_remove(ARRAY[{SWITCHED_ON}], NULL)),
       old.is_active AND events_event.kind = 'hackathon', old.extra, old.created_at
FROM hackathon_supervisor old JOIN events_event ON events_event.id = old.event_id
ORDER BY old.id
"""
COORDINATORS = """
INSERT INTO access_eventjob AS job (event_id, person_id, job, parts, is_active, extra, created_at)
SELECT old.event_id, old.person_id, 'organiser',
       '["edit_event", "see_marks", "edit_teams", "edit_allocations", "edit_rounds", "download", "take_attendance", "see_floors"]'::jsonb
           || CASE WHEN events_event.kind = 'hackathon' THEN '[]'::jsonb ELSE '["give_jobs"]'::jsonb END,
       TRUE, '{}'::jsonb, now()
FROM events_event_coordinators old JOIN events_event ON events_event.id = old.event_id
ORDER BY old.id
ON CONFLICT (event_id, person_id, job) DO UPDATE
SET parts = CASE WHEN job.is_active THEN job.parts || '["edit_event"]'::jsonb ELSE excluded.parts END, is_active = TRUE
"""


class Migration(migrations.Migration):

    dependencies = [
        ("access", "0002_judges"),
        ("events", "0006_students_form_teams"),
        ("hackathon", "0021_judges_are_jobs"),
    ]

    operations = [migrations.RunSQL([SUPERVISORS, COORDINATORS], migrations.RunSQL.noop)]
