"""An event points to its kind. The column keeps the same words, such as "hackathon"."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0009_first_kinds"),
    ]

    operations = [
        migrations.AlterField(
            model_name="event",
            name="kind",
            field=models.ForeignKey(
                db_column="kind",
                default="normal",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="events_of_kind",
                to="events.eventkind",
                to_field="slug",
            ),
        ),
        migrations.AlterField(
            model_name="eventevent",
            name="kind",
            field=models.ForeignKey(
                db_column="kind",
                db_constraint=False,
                default="normal",
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                related_query_name="+",
                to="events.eventkind",
                to_field="slug",
            ),
        ),
    ]
