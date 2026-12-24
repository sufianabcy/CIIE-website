"""The rounds that the lists point at are in the judging app now. The tables and the columns stay as they are."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("attendance", "0003_teams_and_rooms_moved"),
        ("judging", "0001_rounds_and_marks"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name='attendancelist',
                    name='round',
                    field=models.ForeignKey(blank=True, help_text='It has only the teams that go on to this round.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='attendance_lists', to='judging.round'),
                ),
                migrations.AlterField(
                    model_name='attendancelistevent',
                    name='round',
                    field=models.ForeignKey(blank=True, db_constraint=False, help_text='It has only the teams that go on to this round.', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='judging.round'),
                ),
            ],
        ),
    ]
