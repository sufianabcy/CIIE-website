"""Teams, the people in them and the rooms are in the teams app now. Their tables stay as they are."""

import django.db.models.deletion
import pgtrigger.migrations
from django.db import migrations, models

HISTORY_POINTS_AT_A_TEAM = {
    "db_constraint": False, "on_delete": django.db.models.deletion.DO_NOTHING, "related_name": "+", "related_query_name": "+", "to": "teams.team"}


class Migration(migrations.Migration):

    dependencies = [
        ("attendance", "0003_teams_and_rooms_moved"),
        ("hackathon", "0025_who_came_is_in_attendance"),
        ("teams", "0001_teams_and_rooms"),
    ]

    operations = [
        # The teams app has made its own triggers on these tables, which write the same history.
        *(pgtrigger.migrations.RemoveTrigger(model_name=model, name=trigger)
          for model in ("room", "team", "teammember") for trigger in ("insert_insert", "update_update")),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField("assignment", "team", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="assignments", to="teams.team")),
                migrations.AlterField("assignmentevent", "team", models.ForeignKey(**HISTORY_POINTS_AT_A_TEAM)),
                migrations.AlterField("attendance", "team", models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="attendance", to="teams.team")),
                migrations.AlterField("attendanceevent", "team", models.ForeignKey(blank=True, null=True, **HISTORY_POINTS_AT_A_TEAM)),
                migrations.AlterField("roundoutcome", "team", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name="outcomes", to="teams.team")),
                migrations.AlterField("roundoutcomeevent", "team", models.ForeignKey(**HISTORY_POINTS_AT_A_TEAM)),
                migrations.DeleteModel("TeamMemberEvent"), migrations.DeleteModel("TeamMember"),
                migrations.DeleteModel("TeamEvent"), migrations.DeleteModel("Team"),
                migrations.DeleteModel("RoomEvent"), migrations.DeleteModel("Room"),
            ],
        ),
    ]
