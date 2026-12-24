"""The teams and rooms that the lists point at are in the teams app now. The tables and the columns stay as they are."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("attendance", "0002_everything_noted_so_far"),
        ("teams", "0001_teams_and_rooms"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name='attendancelist',
                    name='room',
                    field=models.ForeignKey(blank=True, help_text='It has only the teams in this classroom.', null=True, on_delete=django.db.models.deletion.PROTECT, related_name='attendance_lists', to='teams.room'),
                ),
                migrations.AlterField(
                    model_name='attendancelistevent',
                    name='room',
                    field=models.ForeignKey(blank=True, db_constraint=False, help_text='It has only the teams in this classroom.', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='teams.room'),
                ),
                migrations.AlterField(
                    model_name='presence',
                    name='team',
                    field=models.ForeignKey(blank=True, help_text='The one they were in at that moment.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='presences', to='teams.team'),
                ),
                migrations.AlterField(
                    model_name='presenceevent',
                    name='team',
                    field=models.ForeignKey(blank=True, db_constraint=False, help_text='The one they were in at that moment.', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='teams.team'),
                ),
            ],
        ),
    ]
