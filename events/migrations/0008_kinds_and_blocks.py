import django.db.models.deletion
import pgtrigger.compiler
import pgtrigger.migrations
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0007_people_are_jobs"),
        ("pghistory", "0007_auto_20250421_0444"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="EventKind",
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
                ("name", models.CharField(max_length=60)),
                ("slug", models.SlugField(editable=False, max_length=20, unique=True)),
                (
                    "summary",
                    models.CharField(
                        blank=True, max_length=150, verbose_name="in one line"
                    ),
                ),
                (
                    "blocks",
                    models.JSONField(
                        default=list, help_text="Names from events/blocks.py."
                    ),
                ),
                (
                    "kl_only",
                    models.BooleanField(default=False, verbose_name="KL students only"),
                ),
                (
                    "is_offered",
                    models.BooleanField(
                        default=True, verbose_name="offered for new events"
                    ),
                ),
                ("position", models.PositiveSmallIntegerField(default=0)),
            ],
            options={
                "verbose_name": "kind of event",
                "verbose_name_plural": "kinds of event",
                "ordering": ["position", "name"],
            },
        ),
        migrations.CreateModel(
            name="EventKindEvent",
            fields=[
                ("pgh_id", models.AutoField(primary_key=True, serialize=False)),
                ("pgh_created_at", models.DateTimeField(auto_now_add=True)),
                ("pgh_label", models.TextField(help_text="The event label.")),
                ("id", models.BigIntegerField()),
                ("name", models.CharField(max_length=60)),
                (
                    "slug",
                    models.SlugField(db_index=False, editable=False, max_length=20),
                ),
                (
                    "summary",
                    models.CharField(
                        blank=True, max_length=150, verbose_name="in one line"
                    ),
                ),
                (
                    "blocks",
                    models.JSONField(
                        default=list, help_text="Names from events/blocks.py."
                    ),
                ),
                (
                    "kl_only",
                    models.BooleanField(default=False, verbose_name="KL students only"),
                ),
                (
                    "is_offered",
                    models.BooleanField(
                        default=True, verbose_name="offered for new events"
                    ),
                ),
                ("position", models.PositiveSmallIntegerField(default=0)),
            ],
            options={
                "abstract": False,
            },
        ),
        pgtrigger.migrations.RemoveTrigger(
            model_name="event",
            name="insert_insert",
        ),
        pgtrigger.migrations.RemoveTrigger(
            model_name="event",
            name="update_update",
        ),
        migrations.AddField(
            model_name="event",
            name="asked_at",
            field=models.DateTimeField(
                blank=True,
                editable=False,
                help_text="Set while a draft waits for an admin, who has to look at it before anyone else sees it.",
                null=True,
                verbose_name="asked for a yes at",
            ),
        ),
        migrations.AddField(
            model_name="event",
            name="asked_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="event",
            name="blocks",
            field=models.JSONField(
                db_default=[],
                default=list,
                editable=False,
                help_text="What this event has: names from events/blocks.py.",
            ),
        ),
        migrations.AddField(
            model_name="event",
            name="sent_back_note",
            field=models.CharField(
                blank=True,
                db_default="",
                editable=False,
                help_text="What an admin wants changed first.",
                max_length=500,
            ),
        ),
        migrations.AddField(
            model_name="eventevent",
            name="asked_at",
            field=models.DateTimeField(
                blank=True,
                editable=False,
                help_text="Set while a draft waits for an admin, who has to look at it before anyone else sees it.",
                null=True,
                verbose_name="asked for a yes at",
            ),
        ),
        migrations.AddField(
            model_name="eventevent",
            name="asked_by",
            field=models.ForeignKey(
                blank=True,
                db_constraint=False,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="+",
                related_query_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="eventevent",
            name="blocks",
            field=models.JSONField(
                db_default=[],
                default=list,
                editable=False,
                help_text="What this event has: names from events/blocks.py.",
            ),
        ),
        migrations.AddField(
            model_name="eventevent",
            name="sent_back_note",
            field=models.CharField(
                blank=True,
                db_default="",
                editable=False,
                help_text="What an admin wants changed first.",
                max_length=500,
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="event",
            trigger=pgtrigger.compiler.Trigger(
                name="insert_insert",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    func='INSERT INTO "events_eventevent" ("academic_year", "asked_at", "asked_by_id", "blocks", "created_at", "description", "door_token", "earns_points", "ends_at", "faculty_in_charge_id", "faculty_in_charge_name", "form_version", "id", "is_practice", "kind", "kl_only", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "points_note", "registration_closes_at", "registration_enabled", "registration_opens_at", "report_status", "seats", "sent_back_note", "show_jury_to_students", "slug", "starts_at", "status", "student_lead_id", "student_lead_name", "students_form_teams", "summary", "team_size_max", "team_size_min", "time_slot", "title", "unit", "venue") VALUES (NEW."academic_year", NEW."asked_at", NEW."asked_by_id", NEW."blocks", NEW."created_at", NEW."description", NEW."door_token", NEW."earns_points", NEW."ends_at", NEW."faculty_in_charge_id", NEW."faculty_in_charge_name", NEW."form_version", NEW."id", NEW."is_practice", NEW."kind", NEW."kl_only", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."points_note", NEW."registration_closes_at", NEW."registration_enabled", NEW."registration_opens_at", NEW."report_status", NEW."seats", NEW."sent_back_note", NEW."show_jury_to_students", NEW."slug", NEW."starts_at", NEW."status", NEW."student_lead_id", NEW."student_lead_name", NEW."students_form_teams", NEW."summary", NEW."team_size_max", NEW."team_size_min", NEW."time_slot", NEW."title", NEW."unit", NEW."venue"); RETURN NULL;',
                    hash="304f4567dbab2275116f34e05939a3d86aec07cd",
                    operation="INSERT",
                    pgid="pgtrigger_insert_insert_82b94",
                    table="events_event",
                    when="AFTER",
                ),
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="event",
            trigger=pgtrigger.compiler.Trigger(
                name="update_update",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    condition='WHEN (OLD."academic_year" IS DISTINCT FROM (NEW."academic_year") OR OLD."asked_at" IS DISTINCT FROM (NEW."asked_at") OR OLD."asked_by_id" IS DISTINCT FROM (NEW."asked_by_id") OR OLD."blocks" IS DISTINCT FROM (NEW."blocks") OR OLD."created_at" IS DISTINCT FROM (NEW."created_at") OR OLD."description" IS DISTINCT FROM (NEW."description") OR OLD."door_token" IS DISTINCT FROM (NEW."door_token") OR OLD."earns_points" IS DISTINCT FROM (NEW."earns_points") OR OLD."ends_at" IS DISTINCT FROM (NEW."ends_at") OR OLD."faculty_in_charge_id" IS DISTINCT FROM (NEW."faculty_in_charge_id") OR OLD."faculty_in_charge_name" IS DISTINCT FROM (NEW."faculty_in_charge_name") OR OLD."form_version" IS DISTINCT FROM (NEW."form_version") OR OLD."id" IS DISTINCT FROM (NEW."id") OR OLD."is_practice" IS DISTINCT FROM (NEW."is_practice") OR OLD."kind" IS DISTINCT FROM (NEW."kind") OR OLD."kl_only" IS DISTINCT FROM (NEW."kl_only") OR OLD."points_note" IS DISTINCT FROM (NEW."points_note") OR OLD."registration_closes_at" IS DISTINCT FROM (NEW."registration_closes_at") OR OLD."registration_enabled" IS DISTINCT FROM (NEW."registration_enabled") OR OLD."registration_opens_at" IS DISTINCT FROM (NEW."registration_opens_at") OR OLD."report_status" IS DISTINCT FROM (NEW."report_status") OR OLD."seats" IS DISTINCT FROM (NEW."seats") OR OLD."sent_back_note" IS DISTINCT FROM (NEW."sent_back_note") OR OLD."show_jury_to_students" IS DISTINCT FROM (NEW."show_jury_to_students") OR OLD."slug" IS DISTINCT FROM (NEW."slug") OR OLD."starts_at" IS DISTINCT FROM (NEW."starts_at") OR OLD."status" IS DISTINCT FROM (NEW."status") OR OLD."student_lead_id" IS DISTINCT FROM (NEW."student_lead_id") OR OLD."student_lead_name" IS DISTINCT FROM (NEW."student_lead_name") OR OLD."students_form_teams" IS DISTINCT FROM (NEW."students_form_teams") OR OLD."summary" IS DISTINCT FROM (NEW."summary") OR OLD."team_size_max" IS DISTINCT FROM (NEW."team_size_max") OR OLD."team_size_min" IS DISTINCT FROM (NEW."team_size_min") OR OLD."time_slot" IS DISTINCT FROM (NEW."time_slot") OR OLD."title" IS DISTINCT FROM (NEW."title") OR OLD."unit" IS DISTINCT FROM (NEW."unit") OR OLD."venue" IS DISTINCT FROM (NEW."venue"))',
                    func='INSERT INTO "events_eventevent" ("academic_year", "asked_at", "asked_by_id", "blocks", "created_at", "description", "door_token", "earns_points", "ends_at", "faculty_in_charge_id", "faculty_in_charge_name", "form_version", "id", "is_practice", "kind", "kl_only", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "points_note", "registration_closes_at", "registration_enabled", "registration_opens_at", "report_status", "seats", "sent_back_note", "show_jury_to_students", "slug", "starts_at", "status", "student_lead_id", "student_lead_name", "students_form_teams", "summary", "team_size_max", "team_size_min", "time_slot", "title", "unit", "venue") VALUES (NEW."academic_year", NEW."asked_at", NEW."asked_by_id", NEW."blocks", NEW."created_at", NEW."description", NEW."door_token", NEW."earns_points", NEW."ends_at", NEW."faculty_in_charge_id", NEW."faculty_in_charge_name", NEW."form_version", NEW."id", NEW."is_practice", NEW."kind", NEW."kl_only", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."points_note", NEW."registration_closes_at", NEW."registration_enabled", NEW."registration_opens_at", NEW."report_status", NEW."seats", NEW."sent_back_note", NEW."show_jury_to_students", NEW."slug", NEW."starts_at", NEW."status", NEW."student_lead_id", NEW."student_lead_name", NEW."students_form_teams", NEW."summary", NEW."team_size_max", NEW."team_size_min", NEW."time_slot", NEW."title", NEW."unit", NEW."venue"); RETURN NULL;',
                    hash="b30cd4eedfbc74cfded92696185a73a071eef370",
                    operation="UPDATE",
                    pgid="pgtrigger_update_update_73f59",
                    table="events_event",
                    when="AFTER",
                ),
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="eventkind",
            trigger=pgtrigger.compiler.Trigger(
                name="insert_insert",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    func='INSERT INTO "events_eventkindevent" ("blocks", "id", "is_offered", "kl_only", "name", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "position", "slug", "summary") VALUES (NEW."blocks", NEW."id", NEW."is_offered", NEW."kl_only", NEW."name", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."position", NEW."slug", NEW."summary"); RETURN NULL;',
                    hash="a8f59207b6daaec17bb6b20d0a5c2163959843b8",
                    operation="INSERT",
                    pgid="pgtrigger_insert_insert_cea07",
                    table="events_eventkind",
                    when="AFTER",
                ),
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="eventkind",
            trigger=pgtrigger.compiler.Trigger(
                name="update_update",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    condition="WHEN (OLD.* IS DISTINCT FROM NEW.*)",
                    func='INSERT INTO "events_eventkindevent" ("blocks", "id", "is_offered", "kl_only", "name", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "position", "slug", "summary") VALUES (NEW."blocks", NEW."id", NEW."is_offered", NEW."kl_only", NEW."name", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."position", NEW."slug", NEW."summary"); RETURN NULL;',
                    hash="152e6d96a451a9f759b15d2e8c12a647571a9959",
                    operation="UPDATE",
                    pgid="pgtrigger_update_update_0bd41",
                    table="events_eventkind",
                    when="AFTER",
                ),
            ),
        ),
        migrations.AddField(
            model_name="eventkindevent",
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
            model_name="eventkindevent",
            name="pgh_obj",
            field=models.ForeignKey(
                db_constraint=False,
                on_delete=django.db.models.deletion.DO_NOTHING,
                related_name="events",
                to="events.eventkind",
            ),
        ),
    ]
