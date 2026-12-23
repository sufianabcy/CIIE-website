"""How long an event of each kind usually takes. The 2-hour session is the only first kind that always takes the same time."""

import pgtrigger.compiler
import pgtrigger.migrations
from django.db import migrations, models


def two_hours_for_a_session(apps, schema_editor):
    apps.get_model("events", "EventKind").objects.filter(slug="session", hours=None).update(hours=2)


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0010_kind_is_a_row"),
    ]

    operations = [
        pgtrigger.migrations.RemoveTrigger(
            model_name="eventkind",
            name="insert_insert",
        ),
        pgtrigger.migrations.RemoveTrigger(
            model_name="eventkind",
            name="update_update",
        ),
        migrations.AddField(
            model_name="eventkind",
            name="hours",
            field=models.PositiveSmallIntegerField(
                blank=True, null=True, verbose_name="usual length in hours"
            ),
        ),
        migrations.AddField(
            model_name="eventkindevent",
            name="hours",
            field=models.PositiveSmallIntegerField(
                blank=True, null=True, verbose_name="usual length in hours"
            ),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name="eventkind",
            trigger=pgtrigger.compiler.Trigger(
                name="insert_insert",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    func='INSERT INTO "events_eventkindevent" ("blocks", "hours", "id", "is_offered", "kl_only", "name", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "position", "slug", "summary") VALUES (NEW."blocks", NEW."hours", NEW."id", NEW."is_offered", NEW."kl_only", NEW."name", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."position", NEW."slug", NEW."summary"); RETURN NULL;',
                    hash="bdbc66323d22e930efbc018c3b7106edd0c4e9f9",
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
                    func='INSERT INTO "events_eventkindevent" ("blocks", "hours", "id", "is_offered", "kl_only", "name", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "position", "slug", "summary") VALUES (NEW."blocks", NEW."hours", NEW."id", NEW."is_offered", NEW."kl_only", NEW."name", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."position", NEW."slug", NEW."summary"); RETURN NULL;',
                    hash="a0f1721c7d667cf8328dd94edd0abfa323dbbc59",
                    operation="UPDATE",
                    pgid="pgtrigger_update_update_0bd41",
                    table="events_eventkind",
                    when="AFTER",
                ),
            ),
        ),
        migrations.RunPython(two_hours_for_a_session, migrations.RunPython.noop),
    ]
