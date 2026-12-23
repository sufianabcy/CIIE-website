"""Supervisors and volunteers are in access.EventJob, and a room knows its volunteers. The old tables stay in the database,
unused and without foreign keys: the version before this one still runs if a deploy is rolled back."""

from django.db import migrations, models

DROP_FOREIGN_KEYS = """
DO $$
DECLARE key record;
BEGIN
    FOR key IN
        SELECT conname, conrelid::regclass AS place FROM pg_constraint
        WHERE contype = 'f' AND conrelid IN (
            'hackathon_supervisor'::regclass, 'hackathon_supervisorevent'::regclass, 'hackathon_volunteer'::regclass,
            'hackathon_volunteerevent'::regclass, 'hackathon_volunteer_rooms'::regclass
        )
    LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', key.place, key.conname);
    END LOOP;
END $$
"""


class Migration(migrations.Migration):

    dependencies = [
        ("access", "0004_volunteers"),
        ("hackathon", "0021_judges_are_jobs"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(DROP_FOREIGN_KEYS, migrations.RunSQL.noop)],
            state_operations=[
                migrations.DeleteModel("SupervisorEvent"), migrations.DeleteModel("Supervisor"),
                migrations.DeleteModel("VolunteerEvent"), migrations.DeleteModel("Volunteer"),
            ],
        ),
        migrations.AddField(
            model_name="room",
            name="volunteers",
            field=models.ManyToManyField(
                blank=True, help_text="Who looks after this room. A volunteer sees only their rooms, and takes attendance only there.",
                related_name="rooms", to="access.eventjob",
            ),
        ),
    ]
