"""Rounds, mark sheets, who marks which team, and the marks are in the judging app now. Their tables stay as they are."""

import django.db.models.deletion
import pgtrigger.migrations
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("attendance", "0004_rounds_moved"),
        ("hackathon", "0026_teams_and_rooms_moved_out"),
        ("judging", "0001_rounds_and_marks"),
        ("times", "0002_rounds_moved"),
    ]

    operations = [
        # The judging app has made its own triggers on these tables, which write the same history.
        *(pgtrigger.migrations.RemoveTrigger(model_name=model, name=trigger)
          for model in ("round", "criterion", "assignment", "roundoutcome", "score") for trigger in ("insert_insert", "update_update")),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField("attendance", "round", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name="attendance", to="judging.round")),
                migrations.AlterField("attendanceevent", "round", models.ForeignKey(
                    db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name="+", related_query_name="+",
                    to="judging.round")),
                migrations.DeleteModel("RubricSettings"),
                migrations.DeleteModel("RoundOutcomeEvent"), migrations.DeleteModel("RoundOutcome"),
                migrations.DeleteModel("ScoreEvent"), migrations.DeleteModel("Score"),
                migrations.DeleteModel("MarkChange"),
                migrations.DeleteModel("AssignmentEvent"), migrations.DeleteModel("Assignment"),
                # A round points at one of its criteria, and a criterion at its round.
                migrations.RemoveField("roundevent", "key_criterion"), migrations.RemoveField("round", "key_criterion"),
                migrations.DeleteModel("CriterionEvent"), migrations.DeleteModel("Criterion"),
                migrations.DeleteModel("RoundEvent"), migrations.DeleteModel("Round"),
            ],
        ),
    ]
