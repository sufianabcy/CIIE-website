"""Whoever mentors a team at a hackathon has the mentor's job there. The team still points at them, as before."""

from django.db import migrations

MENTORS = """
INSERT INTO access_eventjob (event_id, person_id, job, parts, is_active, extra, created_at)
SELECT DISTINCT team.event_id, team.mentor_id, 'mentor', '[]'::jsonb, events_event.kind = 'hackathon', '{}'::jsonb, now()
FROM hackathon_team team JOIN events_event ON events_event.id = team.event_id
WHERE team.mentor_id IS NOT NULL
ON CONFLICT (event_id, person_id, job) DO NOTHING
"""


class Migration(migrations.Migration):

    dependencies = [("access", "0004_volunteers")]

    operations = [migrations.RunSQL(MENTORS, migrations.RunSQL.noop)]
