"""Coordinators and the door team are in access.EventJob. The old lists stay in the database, unused and without foreign
keys: the version before this one still runs if a deploy is rolled back."""

from django.db import migrations

DROP_FOREIGN_KEYS = """
DO $$
DECLARE key record;
BEGIN
    FOR key IN
        SELECT conname, conrelid::regclass AS place FROM pg_constraint
        WHERE contype = 'f' AND conrelid IN ('events_event_coordinators'::regclass, 'events_event_door_team'::regclass)
    LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', key.place, key.conname);
    END LOOP;
END $$
"""


class Migration(migrations.Migration):

    dependencies = [
        ("access", "0004_volunteers"),
        ("events", "0006_students_form_teams"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(DROP_FOREIGN_KEYS, migrations.RunSQL.noop)],
            state_operations=[migrations.RemoveField("event", "coordinators"), migrations.RemoveField("event", "door_team")],
        ),
    ]
