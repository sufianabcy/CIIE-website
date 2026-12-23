"""A hackathon's volunteers and the door team of any other event have the volunteer's job, with the same rights as before.

Volunteers keep their switches (their rooms come over with the rooms). The door team could only check people in, and only
at events with a door. Each had no rights at the other kind of event, so there they come over switched off."""

from django.db import migrations

VOLUNTEERS = """
INSERT INTO access_eventjob (event_id, person_id, job, parts, is_active, extra, created_at)
SELECT old.event_id, old.person_id, 'volunteer',
       to_jsonb(array_remove(ARRAY[
           CASE WHEN old.can_team_attendance THEN 'take_attendance' END,
           CASE WHEN old.can_faculty_attendance THEN 'judge_attendance' END,
           CASE WHEN old.can_view_progress THEN 'see_progress' END,
           CASE WHEN old.can_view_floors THEN 'see_floors' END
       ], NULL)),
       old.is_active AND events_event.kind = 'hackathon', old.extra, old.created_at
FROM hackathon_volunteer old JOIN events_event ON events_event.id = old.event_id
ORDER BY old.id
"""
DOOR_TEAM = """
INSERT INTO access_eventjob AS job (event_id, person_id, job, parts, is_active, extra, created_at)
SELECT old.event_id, old.person_id, 'volunteer', '["take_attendance"]'::jsonb, events_event.kind <> 'hackathon', '{}'::jsonb, now()
FROM events_event_door_team old JOIN events_event ON events_event.id = old.event_id
ORDER BY old.id
ON CONFLICT (event_id, person_id, job) DO UPDATE SET parts = excluded.parts, is_active = TRUE WHERE excluded.is_active
"""


class Migration(migrations.Migration):

    dependencies = [("access", "0003_organisers")]

    operations = [migrations.RunSQL([VOLUNTEERS, DOOR_TEAM], migrations.RunSQL.noop)]
