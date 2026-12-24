"""When each team is on, and where: its time in a round, or at the whole event where there are no judges."""

import django.db.models.deletion
import pgtrigger.compiler
import pgtrigger.migrations
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("hackathon", "0026_teams_and_rooms_moved_out"),
        ("pghistory", "0007_auto_20250421_0444"),
        ("teams", "0003_rules_from_the_events"),
    ]

    operations = [
        migrations.CreateModel(
            name="TeamTime",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("starts_at", models.DateTimeField()),
                ("minutes", models.PositiveSmallIntegerField()),
                (
                    "place",
                    models.CharField(
                        blank=True,
                        help_text="Empty: the team stays in its room.",
                        max_length=100,
                    ),
                ),
                (
                    "round",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="times",
                        to="hackathon.round",
                    ),
                ),
                (
                    "team",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="times",
                        to="teams.team",
                    ),
                ),
            ],
            options={
                "verbose_name": "time of a team",
                "verbose_name_plural": "times of teams",
                "ordering": ["starts_at", "place", "id"],
            },
        ),
        migrations.CreateModel(
            name="TeamTimeEvent",
            fields=[
                ("pgh_id", models.AutoField(primary_key=True, serialize=False)),
                ("pgh_created_at", models.DateTimeField(auto_now_add=True)),
                ("pgh_label", models.TextField(help_text="The event label.")),
                ("id", models.BigIntegerField()),
                ("starts_at", models.DateTimeField()),
                ("minutes", models.PositiveSmallIntegerField()),
                (
                    "place",
                    models.CharField(
                        blank=True,
                        help_text="Empty: the team stays in its room.",
                        max_length=100,
                    ),
                ),
                (
                    "pgh_context",
                    models.ForeignKey(
                        db_constraint=False,
                        null=True,
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="+",
                        to="pghistory.context",
                    ),
                ),
                (
                    "pgh_obj",
                    models.ForeignKey(
                        db_constraint=False,
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="events",
                        to="times.teamtime",
                    ),
                ),
                (
                    "round",
                    models.ForeignKey(
                        blank=True,
                        db_constraint=False,
                        null=True,
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="+",
                        related_query_name="+",
                        to="hackathon.round",
                    ),
                ),
                (
                    "team",
                    models.ForeignKey(
                        db_constraint=False,
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="+",
                        related_query_name="+",
                        to="teams.team",
                    ),
                ),
            ],
            options={
                "abstract": False,
            },
        ),
        migrations.AddConstraint(
            model_name="teamtime",
            constraint=models.UniqueConstraint(
                fields=("team", "round"),
                name="one_time_per_team_and_round",
                nulls_distinct=False,
            ),
        ),
        migrations.AddConstraint(
            model_name="teamtime",
            constraint=models.CheckConstraint(
                condition=models.Q(("minutes__gte", 1)),
                name="time_of_a_team_has_a_length",
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="teamtime",
            trigger=pgtrigger.compiler.Trigger(
                name="insert_insert",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    func='INSERT INTO "times_teamtimeevent" ("id", "minutes", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "place", "round_id", "starts_at", "team_id") VALUES (NEW."id", NEW."minutes", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."place", NEW."round_id", NEW."starts_at", NEW."team_id"); RETURN NULL;',
                    hash="40a12b3eca0d914972829aea074f8f93a52c2bfc",
                    operation="INSERT",
                    pgid="pgtrigger_insert_insert_4c863",
                    table="times_teamtime",
                    when="AFTER",
                ),
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="teamtime",
            trigger=pgtrigger.compiler.Trigger(
                name="update_update",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    condition="WHEN (OLD.* IS DISTINCT FROM NEW.*)",
                    func='INSERT INTO "times_teamtimeevent" ("id", "minutes", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "place", "round_id", "starts_at", "team_id") VALUES (NEW."id", NEW."minutes", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."place", NEW."round_id", NEW."starts_at", NEW."team_id"); RETURN NULL;',
                    hash="b94ff14dc023f973e18c317d00c1449e31b7a256",
                    operation="UPDATE",
                    pgid="pgtrigger_update_update_f340b",
                    table="times_teamtime",
                    when="AFTER",
                ),
            ),
        ),
    ]
