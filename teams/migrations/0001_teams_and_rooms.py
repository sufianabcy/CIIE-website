"""Teams, the people in them and the rooms come here from the hackathon app.

No row moves. The tables keep their names, so the version before this one still runs if a deploy is rolled back. What
changes is which app Django counts them to, and with it the names of the triggers that write their history.
"""

import django.db.models.deletion
import django.db.models.functions.text
import pgtrigger.compiler
import pgtrigger.migrations
from django.conf import settings
from django.db import migrations, models

MODELS = "('room', 'roomevent', 'team', 'teamevent', 'teammember', 'teammemberevent')"
# Their rights, and what the admin pages logged about them, hang on these rows.
MOVE_CONTENT_TYPES = "UPDATE django_content_type SET app_label = '{}' WHERE app_label = '{}' AND model IN " + MODELS


class Migration(migrations.Migration):

    dependencies = [
        ("access", "0006_starters"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("events", "0011_usual_hours"),
        ("hackathon", "0025_who_came_is_in_attendance"),
        ("pghistory", "0007_auto_20250421_0444"),
        ("registrations", "0002_email_and_release"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name='Room',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('name', models.CharField(help_text='For example L502: block L, floor 5, room 02.', max_length=100, verbose_name='room number')),
                        ('building', models.CharField(blank=True, max_length=150, verbose_name='building / notes')),
                        ('capacity', models.PositiveIntegerField(blank=True, help_text='How many teams fit. Used by the automatic room assignment.', null=True, verbose_name='max capacity (teams)')),
                        ('block', models.CharField(blank=True, help_text="Read from the code; change it if the code doesn't follow the pattern.", max_length=20)),
                        ('floor', models.CharField(blank=True, help_text="Read from the code; change it if the code doesn't follow the pattern.", max_length=10)),
                        ('code_unread', models.BooleanField(default=False, editable=False, verbose_name='code could not be read')),
                        ('event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='rooms', to='events.event')),
                        ('volunteers', models.ManyToManyField(blank=True, help_text='Who looks after this room. A volunteer sees only their rooms, and takes attendance only there.', related_name='rooms', to='access.eventjob')),
                    ],
                    options={
                        'db_table': 'hackathon_room',
                        'ordering': ['event', 'block', 'floor', 'name'],
                    },
                ),
                migrations.CreateModel(
                    name='RoomEvent',
                    fields=[
                        ('pgh_id', models.AutoField(primary_key=True, serialize=False)),
                        ('pgh_created_at', models.DateTimeField(auto_now_add=True)),
                        ('pgh_label', models.TextField(help_text='The event label.')),
                        ('id', models.BigIntegerField()),
                        ('name', models.CharField(help_text='For example L502: block L, floor 5, room 02.', max_length=100, verbose_name='room number')),
                        ('building', models.CharField(blank=True, max_length=150, verbose_name='building / notes')),
                        ('capacity', models.PositiveIntegerField(blank=True, help_text='How many teams fit. Used by the automatic room assignment.', null=True, verbose_name='max capacity (teams)')),
                        ('block', models.CharField(blank=True, help_text="Read from the code; change it if the code doesn't follow the pattern.", max_length=20)),
                        ('floor', models.CharField(blank=True, help_text="Read from the code; change it if the code doesn't follow the pattern.", max_length=10)),
                        ('code_unread', models.BooleanField(default=False, editable=False, verbose_name='code could not be read')),
                        ('event', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='events.event')),
                        ('pgh_context', models.ForeignKey(db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='pghistory.context')),
                        ('pgh_obj', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='events', to='teams.room')),
                    ],
                    options={
                        'db_table': 'hackathon_roomevent',
                        'abstract': False,
                    },
                ),
                migrations.CreateModel(
                    name='Team',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('name', models.CharField(max_length=150)),
                        ('project_title', models.CharField(blank=True, max_length=200)),
                        ('project_description', models.TextField(blank=True, verbose_name='project description / problem statement')),
                        ('number', models.CharField(blank=True, help_text='From the Team No column of the students Excel. Unique in this hackathon.', max_length=30, verbose_name='team number')),
                        ('category', models.CharField(blank=True, max_length=150)),
                        ('mentor_name', models.CharField(blank=True, help_text='For a mentor who has no account, as written in the upload.', max_length=150)),
                        ('extra', models.JSONField(blank=True, default=dict)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='teams', to='events.event')),
                        ('mentor', models.ForeignKey(blank=True, help_text='A faculty member of this event. They can never be allocated to judge this team.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='mentored_teams', to=settings.AUTH_USER_MODEL)),
                        ('room', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='teams', to='teams.room')),
                    ],
                    options={
                        'db_table': 'hackathon_team',
                        'ordering': ['event', 'name'],
                    },
                ),
                migrations.CreateModel(
                    name='TeamEvent',
                    fields=[
                        ('pgh_id', models.AutoField(primary_key=True, serialize=False)),
                        ('pgh_created_at', models.DateTimeField(auto_now_add=True)),
                        ('pgh_label', models.TextField(help_text='The event label.')),
                        ('id', models.BigIntegerField()),
                        ('name', models.CharField(max_length=150)),
                        ('project_title', models.CharField(blank=True, max_length=200)),
                        ('project_description', models.TextField(blank=True, verbose_name='project description / problem statement')),
                        ('number', models.CharField(blank=True, help_text='From the Team No column of the students Excel. Unique in this hackathon.', max_length=30, verbose_name='team number')),
                        ('category', models.CharField(blank=True, max_length=150)),
                        ('mentor_name', models.CharField(blank=True, help_text='For a mentor who has no account, as written in the upload.', max_length=150)),
                        ('extra', models.JSONField(blank=True, default=dict)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('event', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='events.event')),
                        ('mentor', models.ForeignKey(blank=True, db_constraint=False, help_text='A faculty member of this event. They can never be allocated to judge this team.', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to=settings.AUTH_USER_MODEL)),
                        ('pgh_context', models.ForeignKey(db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='pghistory.context')),
                        ('pgh_obj', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='events', to='teams.team')),
                        ('room', models.ForeignKey(blank=True, db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='teams.room')),
                    ],
                    options={
                        'db_table': 'hackathon_teamevent',
                        'abstract': False,
                    },
                ),
                migrations.CreateModel(
                    name='TeamMember',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('is_leader', models.BooleanField(default=False, verbose_name='team leader')),
                        ('extra', models.JSONField(blank=True, default=dict)),
                        ('registration', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='team_membership', to='registrations.registration')),
                        ('team', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='members', to='teams.team')),
                    ],
                    options={
                        'verbose_name': 'team member',
                        'db_table': 'hackathon_teammember',
                        'ordering': ['team', '-is_leader', 'registration__person__full_name'],
                    },
                ),
                migrations.CreateModel(
                    name='TeamMemberEvent',
                    fields=[
                        ('pgh_id', models.AutoField(primary_key=True, serialize=False)),
                        ('pgh_created_at', models.DateTimeField(auto_now_add=True)),
                        ('pgh_label', models.TextField(help_text='The event label.')),
                        ('id', models.BigIntegerField()),
                        ('is_leader', models.BooleanField(default=False, verbose_name='team leader')),
                        ('extra', models.JSONField(blank=True, default=dict)),
                        ('pgh_context', models.ForeignKey(db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='pghistory.context')),
                        ('pgh_obj', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='events', to='teams.teammember')),
                        ('registration', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='registrations.registration')),
                        ('team', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='teams.team')),
                    ],
                    options={
                        'db_table': 'hackathon_teammemberevent',
                        'abstract': False,
                    },
                ),
                migrations.AddConstraint(
                    model_name='room',
                    constraint=models.UniqueConstraint(models.F('event'), django.db.models.functions.text.Lower('name'), name='room_name_unique_per_event'),
                ),
                migrations.AddConstraint(
                    model_name='team',
                    constraint=models.UniqueConstraint(models.F('event'), django.db.models.functions.text.Lower(django.db.models.functions.text.Trim(models.Func(models.F('name'), models.Value('\\s+'), models.Value(' '), models.Value('g'), function='REGEXP_REPLACE'))), name='team_name_unique_per_event_normalised'),
                ),
                migrations.AddConstraint(
                    model_name='team',
                    constraint=models.UniqueConstraint(condition=models.Q(('number', ''), _negated=True), fields=('event', 'number'), name='team_number_unique_per_event'),
                ),
                migrations.AddConstraint(
                    model_name='teammember',
                    constraint=models.UniqueConstraint(condition=models.Q(('is_leader', True)), fields=('team',), name='one_leader_per_team'),
                ),
            ],
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='room',
            trigger=pgtrigger.compiler.Trigger(name='insert_insert', sql=pgtrigger.compiler.UpsertTriggerSql(func='INSERT INTO "hackathon_roomevent" ("block", "building", "capacity", "code_unread", "event_id", "floor", "id", "name", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id") VALUES (NEW."block", NEW."building", NEW."capacity", NEW."code_unread", NEW."event_id", NEW."floor", NEW."id", NEW."name", _pgh_attach_context(), NOW(), \'insert\', NEW."id"); RETURN NULL;', hash='a202914c3241e76316bbfc3942e99e88edc2826d', operation='INSERT', pgid='pgtrigger_insert_insert_406c1', table='hackathon_room', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='room',
            trigger=pgtrigger.compiler.Trigger(name='update_update', sql=pgtrigger.compiler.UpsertTriggerSql(condition='WHEN (OLD.* IS DISTINCT FROM NEW.*)', func='INSERT INTO "hackathon_roomevent" ("block", "building", "capacity", "code_unread", "event_id", "floor", "id", "name", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id") VALUES (NEW."block", NEW."building", NEW."capacity", NEW."code_unread", NEW."event_id", NEW."floor", NEW."id", NEW."name", _pgh_attach_context(), NOW(), \'update\', NEW."id"); RETURN NULL;', hash='bd61ed714579c976569acdf00d12dafbc023c7f7', operation='UPDATE', pgid='pgtrigger_update_update_74c8f', table='hackathon_room', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='team',
            trigger=pgtrigger.compiler.Trigger(name='insert_insert', sql=pgtrigger.compiler.UpsertTriggerSql(func='INSERT INTO "hackathon_teamevent" ("category", "created_at", "event_id", "extra", "id", "mentor_id", "mentor_name", "name", "number", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "project_description", "project_title", "room_id") VALUES (NEW."category", NEW."created_at", NEW."event_id", NEW."extra", NEW."id", NEW."mentor_id", NEW."mentor_name", NEW."name", NEW."number", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."project_description", NEW."project_title", NEW."room_id"); RETURN NULL;', hash='239f49e77b2a2a8b8df16adf56fff78a65b16ff7', operation='INSERT', pgid='pgtrigger_insert_insert_59b08', table='hackathon_team', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='team',
            trigger=pgtrigger.compiler.Trigger(name='update_update', sql=pgtrigger.compiler.UpsertTriggerSql(condition='WHEN (OLD.* IS DISTINCT FROM NEW.*)', func='INSERT INTO "hackathon_teamevent" ("category", "created_at", "event_id", "extra", "id", "mentor_id", "mentor_name", "name", "number", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "project_description", "project_title", "room_id") VALUES (NEW."category", NEW."created_at", NEW."event_id", NEW."extra", NEW."id", NEW."mentor_id", NEW."mentor_name", NEW."name", NEW."number", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."project_description", NEW."project_title", NEW."room_id"); RETURN NULL;', hash='166e35eb71ae11a982792f4dd50dd2d84d63cf5b', operation='UPDATE', pgid='pgtrigger_update_update_17c2b', table='hackathon_team', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='teammember',
            trigger=pgtrigger.compiler.Trigger(name='insert_insert', sql=pgtrigger.compiler.UpsertTriggerSql(func='INSERT INTO "hackathon_teammemberevent" ("extra", "id", "is_leader", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "registration_id", "team_id") VALUES (NEW."extra", NEW."id", NEW."is_leader", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."registration_id", NEW."team_id"); RETURN NULL;', hash='b9fb08567c9b24153e7f56285026b05e9e0e771e', operation='INSERT', pgid='pgtrigger_insert_insert_bcf2c', table='hackathon_teammember', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='teammember',
            trigger=pgtrigger.compiler.Trigger(name='update_update', sql=pgtrigger.compiler.UpsertTriggerSql(condition='WHEN (OLD.* IS DISTINCT FROM NEW.*)', func='INSERT INTO "hackathon_teammemberevent" ("extra", "id", "is_leader", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "registration_id", "team_id") VALUES (NEW."extra", NEW."id", NEW."is_leader", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."registration_id", NEW."team_id"); RETURN NULL;', hash='bc80ae0516b9d3fb7393fe3dc6650bea3fd01fbe', operation='UPDATE', pgid='pgtrigger_update_update_73ecb', table='hackathon_teammember', when='AFTER')),
        ),
        migrations.RunSQL(MOVE_CONTENT_TYPES.format("teams", "hackathon"), MOVE_CONTENT_TYPES.format("hackathon", "teams")),
    ]
