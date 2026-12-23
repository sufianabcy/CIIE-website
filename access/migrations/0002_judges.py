"""Everyone who judges at a hackathon has a judge's job there. Each keeps its id from the old table of judges, because
allocations and attendance point at it. New jobs start well after those ids, so that they never meet one that an older
version of the portal gave to a judge."""

from django.db import migrations

COPY = """
INSERT INTO access_eventjob (id, event_id, person_id, job, parts, is_active, extra, created_at)
SELECT id, event_id, person_id, 'judge', '[]'::jsonb, is_active, extra, created_at FROM hackathon_eventfaculty
"""
NEXT_ID = """
SELECT setval(pg_get_serial_sequence('access_eventjob', 'id'), MAX(id) + 1000)
FROM access_eventjob HAVING MAX(id) IS NOT NULL
"""


class Migration(migrations.Migration):

    dependencies = [
        ("access", "0001_initial"),
        ("hackathon", "0020_star_ratings"),
    ]

    operations = [migrations.RunSQL([COPY, NEXT_ID], migrations.RunSQL.noop)]
