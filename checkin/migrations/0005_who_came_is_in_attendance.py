"""Who came is in the attendance app. The old table stays in the database, unused and without foreign keys: the version before
this one still runs if a deploy is rolled back."""

from django.db import migrations

DROP_FOREIGN_KEYS = """
DO $$
DECLARE key record;
BEGIN
    FOR key IN SELECT conname FROM pg_constraint WHERE contype = 'f' AND conrelid = 'checkin_checkin'::regclass
    LOOP
        EXECUTE format('ALTER TABLE checkin_checkin DROP CONSTRAINT %I', key.conname);
    END LOOP;
END $$
"""


class Migration(migrations.Migration):

    dependencies = [
        ("attendance", "0002_everything_noted_so_far"),
        ("checkin", "0004_ticked_on_the_list"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(DROP_FOREIGN_KEYS, migrations.RunSQL.noop)],
            state_operations=[migrations.DeleteModel("CheckInEvent"), migrations.DeleteModel("CheckIn")],
        ),
    ]
