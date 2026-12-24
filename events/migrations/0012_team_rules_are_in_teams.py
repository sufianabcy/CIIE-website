"""How teams work at an event has a table of its own now (teams.TeamRules), and the event doesn't know those three things any more.

The columns stay in the database, with a value for the rows that no longer name them: after a rollback the version before this
one still finds them there.
"""

import pgtrigger.compiler
import pgtrigger.migrations
from django.db import migrations, models

TABLES = ("event", "eventevent")
COLUMNS = {
    "team_size_min": models.PositiveSmallIntegerField(default=1, db_default=1),
    "team_size_max": models.PositiveSmallIntegerField(default=6, db_default=6),
    "students_form_teams": models.BooleanField(default=True, db_default=True),
}
STILL_THERE = [migrations.AlterField(table, name, column) for table in TABLES for name, column in COLUMNS.items()]
GONE = [migrations.RemoveField(table, name) for table in TABLES for name in COLUMNS]


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0011_usual_hours"),
        ("teams", "0003_rules_from_the_events"),
    ]

    operations = [
        pgtrigger.migrations.RemoveTrigger(
            model_name="event",
            name="insert_insert",
        ),
        pgtrigger.migrations.RemoveTrigger(
            model_name="event",
            name="update_update",
        ),
        *STILL_THERE,
        migrations.SeparateDatabaseAndState(state_operations=GONE),
        pgtrigger.migrations.AddTrigger(
            model_name="event",
            trigger=pgtrigger.compiler.Trigger(
                name="insert_insert",
                sql=pgtrigger.compiler.UpsertTriggerSql(
                    func='INSERT INTO "events_eventevent" ("academic_year", "asked_at", "asked_by_id", "blocks", "created_at", "description", "door_token", "earns_points", "ends_at", "faculty_in_charge_id", "faculty_in_charge_name", "form_version", "id", "is_practice", "kind", "kl_only", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "points_note", "registration_closes_at", "registration_enabled", "registration_opens_at", "report_status", "seats", "sent_back_note", "show_jury_to_students", "slug", "starts_at", "status", "student_lead_id", "student_lead_name", "summary", "time_slot", "title", "unit", "venue") VALUES (NEW."academic_year", NEW."asked_at", NEW."asked_by_id", NEW."blocks", NEW."created_at", NEW."description", NEW."door_token", NEW."earns_points", NEW."ends_at", NEW."faculty_in_charge_id", NEW."faculty_in_charge_name", NEW."form_version", NEW."id", NEW."is_practice", NEW."kind", NEW."kl_only", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."points_note", NEW."registration_closes_at", NEW."registration_enabled", NEW."registration_opens_at", NEW."report_status", NEW."seats", NEW."sent_back_note", NEW."show_jury_to_students", NEW."slug", NEW."starts_at", NEW."status", NEW."student_lead_id", NEW."student_lead_name", NEW."summary", NEW."time_slot", NEW."title", NEW."unit", NEW."venue"); RETURN NULL;',
                    hash="939b10e13f1ec234cc8ffd6d6c0e8d01b9dcc5af",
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
                    condition='WHEN (OLD."academic_year" IS DISTINCT FROM (NEW."academic_year") OR OLD."asked_at" IS DISTINCT FROM (NEW."asked_at") OR OLD."asked_by_id" IS DISTINCT FROM (NEW."asked_by_id") OR OLD."blocks" IS DISTINCT FROM (NEW."blocks") OR OLD."created_at" IS DISTINCT FROM (NEW."created_at") OR OLD."description" IS DISTINCT FROM (NEW."description") OR OLD."door_token" IS DISTINCT FROM (NEW."door_token") OR OLD."earns_points" IS DISTINCT FROM (NEW."earns_points") OR OLD."ends_at" IS DISTINCT FROM (NEW."ends_at") OR OLD."faculty_in_charge_id" IS DISTINCT FROM (NEW."faculty_in_charge_id") OR OLD."faculty_in_charge_name" IS DISTINCT FROM (NEW."faculty_in_charge_name") OR OLD."form_version" IS DISTINCT FROM (NEW."form_version") OR OLD."id" IS DISTINCT FROM (NEW."id") OR OLD."is_practice" IS DISTINCT FROM (NEW."is_practice") OR OLD."kind" IS DISTINCT FROM (NEW."kind") OR OLD."kl_only" IS DISTINCT FROM (NEW."kl_only") OR OLD."points_note" IS DISTINCT FROM (NEW."points_note") OR OLD."registration_closes_at" IS DISTINCT FROM (NEW."registration_closes_at") OR OLD."registration_enabled" IS DISTINCT FROM (NEW."registration_enabled") OR OLD."registration_opens_at" IS DISTINCT FROM (NEW."registration_opens_at") OR OLD."report_status" IS DISTINCT FROM (NEW."report_status") OR OLD."seats" IS DISTINCT FROM (NEW."seats") OR OLD."sent_back_note" IS DISTINCT FROM (NEW."sent_back_note") OR OLD."show_jury_to_students" IS DISTINCT FROM (NEW."show_jury_to_students") OR OLD."slug" IS DISTINCT FROM (NEW."slug") OR OLD."starts_at" IS DISTINCT FROM (NEW."starts_at") OR OLD."status" IS DISTINCT FROM (NEW."status") OR OLD."student_lead_id" IS DISTINCT FROM (NEW."student_lead_id") OR OLD."student_lead_name" IS DISTINCT FROM (NEW."student_lead_name") OR OLD."summary" IS DISTINCT FROM (NEW."summary") OR OLD."time_slot" IS DISTINCT FROM (NEW."time_slot") OR OLD."title" IS DISTINCT FROM (NEW."title") OR OLD."unit" IS DISTINCT FROM (NEW."unit") OR OLD."venue" IS DISTINCT FROM (NEW."venue"))',
                    func='INSERT INTO "events_eventevent" ("academic_year", "asked_at", "asked_by_id", "blocks", "created_at", "description", "door_token", "earns_points", "ends_at", "faculty_in_charge_id", "faculty_in_charge_name", "form_version", "id", "is_practice", "kind", "kl_only", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "points_note", "registration_closes_at", "registration_enabled", "registration_opens_at", "report_status", "seats", "sent_back_note", "show_jury_to_students", "slug", "starts_at", "status", "student_lead_id", "student_lead_name", "summary", "time_slot", "title", "unit", "venue") VALUES (NEW."academic_year", NEW."asked_at", NEW."asked_by_id", NEW."blocks", NEW."created_at", NEW."description", NEW."door_token", NEW."earns_points", NEW."ends_at", NEW."faculty_in_charge_id", NEW."faculty_in_charge_name", NEW."form_version", NEW."id", NEW."is_practice", NEW."kind", NEW."kl_only", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."points_note", NEW."registration_closes_at", NEW."registration_enabled", NEW."registration_opens_at", NEW."report_status", NEW."seats", NEW."sent_back_note", NEW."show_jury_to_students", NEW."slug", NEW."starts_at", NEW."status", NEW."student_lead_id", NEW."student_lead_name", NEW."summary", NEW."time_slot", NEW."title", NEW."unit", NEW."venue"); RETURN NULL;',
                    hash="3318c487585528a157c6bd405874e9f6cbdf75dd",
                    operation="UPDATE",
                    pgid="pgtrigger_update_update_73f59",
                    table="events_event",
                    when="AFTER",
                ),
            ),
        ),
    ]
