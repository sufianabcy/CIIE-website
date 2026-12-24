"""The rules of an event for its teams, a list of problems to pick from, and a team's idea: who sent it in, when, and its slides."""

import django.db.models.deletion
import pgtrigger.compiler
import pgtrigger.migrations
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0011_usual_hours"),
        ("pghistory", "0007_auto_20250421_0444"),
        ("teams", "0001_teams_and_rooms"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Problem",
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
                (
                    "position",
                    models.PositiveSmallIntegerField(default=0, verbose_name="number"),
                ),
                ("title", models.CharField(max_length=200)),
                ("details", models.TextField(blank=True)),
                (
                    "most_teams",
                    models.PositiveSmallIntegerField(
                        blank=True,
                        help_text="Empty: as many as like.",
                        null=True,
                        verbose_name="how many teams can pick it",
                    ),
                ),
            ],
            options={
                "ordering": ["event", "position", "id"],
            },
        ),
        migrations.CreateModel(
            name="ProblemEvent",
            fields=[
                ("pgh_id", models.AutoField(primary_key=True, serialize=False)),
                ("pgh_created_at", models.DateTimeField(auto_now_add=True)),
                ("pgh_label", models.TextField(help_text="The event label.")),
                ("id", models.BigIntegerField()),
                (
                    "position",
                    models.PositiveSmallIntegerField(default=0, verbose_name="number"),
                ),
                ("title", models.CharField(max_length=200)),
                ("details", models.TextField(blank=True)),
                (
                    "most_teams",
                    models.PositiveSmallIntegerField(
                        blank=True,
                        help_text="Empty: as many as like.",
                        null=True,
                        verbose_name="how many teams can pick it",
                    ),
                ),
            ],
            options={
                "abstract": False,
            },
        ),
        migrations.CreateModel(
            name="TeamRules",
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
                (
                    "smallest",
                    models.PositiveSmallIntegerField(
                        default=1,
                        help_text="1 if someone may come alone.",
                        verbose_name="smallest team",
                    ),
                ),
                (
                    "largest",
                    models.PositiveSmallIntegerField(
                        default=6,
                        help_text="Everyone in the team, with its leader.",
                        verbose_name="largest team",
                    ),
                ),
                (
                    "people_make_teams",
                    models.BooleanField(
                        default=True,
                        help_text="Off: only the organisers put people in teams. Teams also lock by themselves once the judges have theirs.",
                        verbose_name="people make their own teams",
                    ),
                ),
                (
                    "problems_from",
                    models.DateTimeField(
                        blank=True,
                        help_text="Empty: right away.",
                        null=True,
                        verbose_name="teams see the problems from",
                    ),
                ),
                (
                    "ideas_until",
                    models.DateTimeField(
                        blank=True,
                        help_text="Empty: until the event is over.",
                        null=True,
                        verbose_name="teams can pick a problem and send in their idea until",
                    ),
                ),
            ],
            options={
                "verbose_name": "team rules",
                "verbose_name_plural": "team rules",
            },
        ),
        migrations.CreateModel(
            name="TeamRulesEvent",
            fields=[
                ("pgh_id", models.AutoField(primary_key=True, serialize=False)),
                ("pgh_created_at", models.DateTimeField(auto_now_add=True)),
                ("pgh_label", models.TextField(help_text="The event label.")),
                ("id", models.BigIntegerField()),
                (
                    "smallest",
                    models.PositiveSmallIntegerField(
                        default=1,
                        help_text="1 if someone may come alone.",
                        verbose_name="smallest team",
                    ),
                ),
                (
                    "largest",
                    models.PositiveSmallIntegerField(
                        default=6,
                        help_text="Everyone in the team, with its leader.",
                        verbose_name="largest team",
                    ),
                ),
                (
                    "people_make_teams",
                    models.BooleanField(
                        default=True,
                        help_text="Off: only the organisers put people in teams. Teams also lock by themselves once the judges have theirs.",
                        verbose_name="people make their own teams",
                    ),
                ),
                (
                    "problems_from",
                    models.DateTimeField(
                        blank=True,
                        help_text="Empty: right away.",
                        null=True,
                        verbose_name="teams see the problems from",
                    ),
                ),
                (
                    "ideas_until",
                    models.DateTimeField(
                        blank=True,
                        help_text="Empty: until the event is over.",
                        null=True,
                        verbose_name="teams can pick a problem and send in their idea until",
                    ),
                ),
            ],
            options={
                "abstract": False,
            },
        ),
        pgtrigger.migrations.RemoveTrigger(
            model_name="team",
            name="insert_insert",
        ),
        pgtrigger.migrations.RemoveTrigger(
            model_name="team",
            name="update_update",
        ),
        migrations.AddField(
            model_name="team",
            name="idea_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="team",
            name="idea_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                help_text="Who in the team sent the idea in, or changed it last.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="team",
            name="link",
            field=models.URLField(
                blank=True,
                db_default="",
                max_length=500,
                verbose_name="link to its slides",
            ),
        ),
        migrations.AddField(
            model_name="teamevent",
            name="idea_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="teamevent",
            name="idea_by",
            field=models.ForeignKey(
                blank=True,
                db_constraint=False,
                editable=False,
                help_text="Who in the team sent the idea in, or changed it last.",
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                related_query_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="teamevent",
            name="link",
            field=models.URLField(
                blank=True,
                db_default="",
                max_length=500,
                verbose_name="link to its slides",
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="team",
            trigger=pgtrigger.compiler.Trigger(
                name="insert_insert",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    func='INSERT INTO "hackathon_teamevent" ("category", "created_at", "event_id", "extra", "id", "idea_at", "idea_by_id", "link", "mentor_id", "mentor_name", "name", "number", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "problem_id", "project_description", "project_title", "room_id") VALUES (NEW."category", NEW."created_at", NEW."event_id", NEW."extra", NEW."id", NEW."idea_at", NEW."idea_by_id", NEW."link", NEW."mentor_id", NEW."mentor_name", NEW."name", NEW."number", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."problem_id", NEW."project_description", NEW."project_title", NEW."room_id"); RETURN NULL;',
                    hash="38dacfae9216f140b771aec4d52d53b53f657040",
                    operation="INSERT",
                    pgid="pgtrigger_insert_insert_59b08",
                    table="hackathon_team",
                    when="AFTER",
                ),
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="team",
            trigger=pgtrigger.compiler.Trigger(
                name="update_update",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    condition="WHEN (OLD.* IS DISTINCT FROM NEW.*)",
                    func='INSERT INTO "hackathon_teamevent" ("category", "created_at", "event_id", "extra", "id", "idea_at", "idea_by_id", "link", "mentor_id", "mentor_name", "name", "number", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "problem_id", "project_description", "project_title", "room_id") VALUES (NEW."category", NEW."created_at", NEW."event_id", NEW."extra", NEW."id", NEW."idea_at", NEW."idea_by_id", NEW."link", NEW."mentor_id", NEW."mentor_name", NEW."name", NEW."number", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."problem_id", NEW."project_description", NEW."project_title", NEW."room_id"); RETURN NULL;',
                    hash="d8f000f7c7289197cab8478a07290900ce2a1967",
                    operation="UPDATE",
                    pgid="pgtrigger_update_update_17c2b",
                    table="hackathon_team",
                    when="AFTER",
                ),
            ),
        ),
        migrations.AddField(
            model_name="problem",
            name="event",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="problems",
                to="events.event",
            ),
        ),
        migrations.AddField(
            model_name="team",
            name="problem",
            field=models.ForeignKey(
                blank=True,
                help_text="The one it picked from the list.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="teams",
                to="teams.problem",
            ),
        ),
        migrations.AddField(
            model_name="teamevent",
            name="problem",
            field=models.ForeignKey(
                blank=True,
                db_constraint=False,
                help_text="The one it picked from the list.",
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                related_query_name="+",
                to="teams.problem",
            ),
        ),
        migrations.AddField(
            model_name="problemevent",
            name="event",
            field=models.ForeignKey(
                db_constraint=False,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                related_query_name="+",
                to="events.event",
            ),
        ),
        migrations.AddField(
            model_name="problemevent",
            name="pgh_context",
            field=models.ForeignKey(
                db_constraint=False,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                to="pghistory.context",
            ),
        ),
        migrations.AddField(
            model_name="problemevent",
            name="pgh_obj",
            field=models.ForeignKey(
                db_constraint=False,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="events",
                to="teams.problem",
            ),
        ),
        migrations.AddField(
            model_name="teamrules",
            name="event",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="team_rules",
                to="events.event",
            ),
        ),
        migrations.AddField(
            model_name="teamrulesevent",
            name="event",
            field=models.ForeignKey(
                db_constraint=False,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                related_query_name="+",
                to="events.event",
            ),
        ),
        migrations.AddField(
            model_name="teamrulesevent",
            name="pgh_context",
            field=models.ForeignKey(
                db_constraint=False,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                to="pghistory.context",
            ),
        ),
        migrations.AddField(
            model_name="teamrulesevent",
            name="pgh_obj",
            field=models.ForeignKey(
                db_constraint=False,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="events",
                to="teams.teamrules",
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="problem",
            trigger=pgtrigger.compiler.Trigger(
                name="insert_insert",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    func='INSERT INTO "teams_problemevent" ("details", "event_id", "id", "most_teams", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "position", "title") VALUES (NEW."details", NEW."event_id", NEW."id", NEW."most_teams", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."position", NEW."title"); RETURN NULL;',
                    hash="7718ec3ecdc1ff5bb96aa3406f4e003a3e35e6be",
                    operation="INSERT",
                    pgid="pgtrigger_insert_insert_02ed9",
                    table="teams_problem",
                    when="AFTER",
                ),
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="problem",
            trigger=pgtrigger.compiler.Trigger(
                name="update_update",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    condition="WHEN (OLD.* IS DISTINCT FROM NEW.*)",
                    func='INSERT INTO "teams_problemevent" ("details", "event_id", "id", "most_teams", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "position", "title") VALUES (NEW."details", NEW."event_id", NEW."id", NEW."most_teams", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."position", NEW."title"); RETURN NULL;',
                    hash="4001a77556e70ddf95043188f0c186041f9701e7",
                    operation="UPDATE",
                    pgid="pgtrigger_update_update_f956b",
                    table="teams_problem",
                    when="AFTER",
                ),
            ),
        ),
        migrations.AddConstraint(
            model_name="teamrules",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("largest__gte", models.F("smallest")), ("smallest__gte", 1)
                ),
                name="team_sizes_make_sense",
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="teamrules",
            trigger=pgtrigger.compiler.Trigger(
                name="insert_insert",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    func='INSERT INTO "teams_teamrulesevent" ("event_id", "id", "ideas_until", "largest", "people_make_teams", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "problems_from", "smallest") VALUES (NEW."event_id", NEW."id", NEW."ideas_until", NEW."largest", NEW."people_make_teams", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."problems_from", NEW."smallest"); RETURN NULL;',
                    hash="bb85718ab0594472994d51d0c4248a17d95d56fb",
                    operation="INSERT",
                    pgid="pgtrigger_insert_insert_916b2",
                    table="teams_teamrules",
                    when="AFTER",
                ),
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="teamrules",
            trigger=pgtrigger.compiler.Trigger(
                name="update_update",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    condition="WHEN (OLD.* IS DISTINCT FROM NEW.*)",
                    func='INSERT INTO "teams_teamrulesevent" ("event_id", "id", "ideas_until", "largest", "people_make_teams", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "problems_from", "smallest") VALUES (NEW."event_id", NEW."id", NEW."ideas_until", NEW."largest", NEW."people_make_teams", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."problems_from", NEW."smallest"); RETURN NULL;',
                    hash="8a5f14d1bb1b289629e0b6e9540308de7f5c1102",
                    operation="UPDATE",
                    pgid="pgtrigger_update_update_5ed5c",
                    table="teams_teamrules",
                    when="AFTER",
                ),
            ),
        ),
    ]
