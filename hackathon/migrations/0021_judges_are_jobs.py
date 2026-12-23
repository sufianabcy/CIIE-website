"""Allocations and attendance point at the judges in access.EventJob. The old table of judges stays in the database,
unused and without foreign keys: the version before this one still runs if a deploy is rolled back."""

import django.db.models.deletion
from django.db import migrations, models

DROP_FOREIGN_KEYS = """
DO $$
DECLARE key record;
BEGIN
    FOR key IN
        SELECT conname, conrelid::regclass AS place FROM pg_constraint
        WHERE contype = 'f' AND conrelid IN ('hackathon_eventfaculty'::regclass, 'hackathon_eventfacultyevent'::regclass)
    LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', key.place, key.conname);
    END LOOP;
END $$
"""


class Migration(migrations.Migration):

    dependencies = [
        ("access", "0002_judges"),
        ("hackathon", "0020_star_ratings"),
    ]

    operations = [
        migrations.AlterField(
            model_name="assignment",
            name="faculty",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="assignments", to="access.eventjob"),
        ),
        migrations.AlterField(
            model_name="assignmentevent",
            name="faculty",
            field=models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name="+", related_query_name="+", to="access.eventjob"),
        ),
        migrations.AlterField(
            model_name="attendance",
            name="faculty",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="attendance", to="access.eventjob"),
        ),
        migrations.AlterField(
            model_name="attendanceevent",
            name="faculty",
            field=models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name="+", related_query_name="+", to="access.eventjob"),
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(DROP_FOREIGN_KEYS, migrations.RunSQL.noop)],
            state_operations=[migrations.DeleteModel("EventFacultyEvent"), migrations.DeleteModel("EventFaculty")],
        ),
    ]
