"""Whether all rounds count for who is best, or only the last one. All of them do at a hackathon, as before.

The database fills it in where nothing says it, so the version before this one can still make these rows after a rollback.
"""

from django.db import migrations, models


def the_last_round_decides(apps, schema_editor):
    apps.get_model("judging", "RubricSettings").objects.exclude(event__kind="hackathon").update(all_rounds_count=False)


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0013_open_for_students"),
        ("judging", "0001_rounds_and_marks"),
    ]

    operations = [
        migrations.AddField(
            model_name="rubricsettings",
            name="all_rounds_count",
            field=models.BooleanField(
                db_default=True, default=True,
                help_text="On: the best team has the best marks in all rounds together. Off: in the last round.",
            ),
        ),
        migrations.RunPython(the_last_round_decides, migrations.RunPython.noop),
    ]
