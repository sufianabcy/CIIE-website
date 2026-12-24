"""The rounds that the times point at are in the judging app now. The tables and the columns stay as they are."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("judging", "0001_rounds_and_marks"),
        ("times", "0001_times_of_teams"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name='teamtime',
                    name='round',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='times', to='judging.round'),
                ),
                migrations.AlterField(
                    model_name='teamtimeevent',
                    name='round',
                    field=models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='judging.round'),
                ),
            ],
        ),
    ]
