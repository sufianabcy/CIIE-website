"""The attendance of each classroom is in the attendance app. The old tables stay in the database, unused and without foreign
keys: the version before this one still runs if a deploy is rolled back."""

from django.db import migrations

DROP_FOREIGN_KEYS = """
DO $$
DECLARE key record;
BEGIN
    FOR key IN
        SELECT conname, conrelid::regclass AS place FROM pg_constraint
        WHERE contype = 'f' AND conrelid IN (
            'hackathon_attendancesession'::regclass, 'hackathon_sessionmark'::regclass, 'hackathon_attendancerequest'::regclass
        )
    LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', key.place, key.conname);
    END LOOP;
END $$
"""


class Migration(migrations.Migration):

    dependencies = [
        ("attendance", "0002_everything_noted_so_far"),
        ("hackathon", "0024_no_place_no_team"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(DROP_FOREIGN_KEYS, migrations.RunSQL.noop)],
            state_operations=[
                migrations.DeleteModel("AttendanceRequestEvent"), migrations.DeleteModel("AttendanceRequest"),
                migrations.DeleteModel("SessionMark"),
                migrations.DeleteModel("AttendanceSessionEvent"), migrations.DeleteModel("AttendanceSession"),
            ],
        ),
    ]
