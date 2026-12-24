"""Rounds, mark sheets, who marks which team, and the marks come here from the hackathon app.

No row moves. The tables keep their names, so the version before this one still runs if a deploy is rolled back. What
changes is which app Django counts them to, and with it the names of the triggers that write their history.
"""

import django.core.validators
import django.db.models.deletion
import django.utils.timezone
import pgtrigger.compiler
import pgtrigger.migrations
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models

MODELS = (
    "('assignment', 'assignmentevent', 'criterion', 'criterionevent', 'markchange', 'round', 'roundevent',"
    " 'roundoutcome', 'roundoutcomeevent', 'rubricsettings', 'score', 'scoreevent')"
)
# Their rights, and what the admin pages logged about them, hang on these rows.
MOVE_CONTENT_TYPES = "UPDATE django_content_type SET app_label = '{}' WHERE app_label = '{}' AND model IN " + MODELS


class Migration(migrations.Migration):

    dependencies = [
        ("access", "0006_starters"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("events", "0013_open_for_students"),
        ("hackathon", "0026_teams_and_rooms_moved_out"),
        ("pghistory", "0007_auto_20250421_0444"),
        ("teams", "0003_rules_from_the_events"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name='Criterion',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('label', models.CharField(max_length=200)),
                        ('tag', models.CharField(blank=True, help_text='A short tag, e.g. Q3.', max_length=60)),
                        ('strong_text', models.TextField(blank=True, verbose_name='strong looks like')),
                        ('weak_text', models.TextField(blank=True, verbose_name='weak looks like')),
                        ('description', models.CharField(blank=True, help_text='What faculty should look for. Shown next to the marks box.', max_length=500, verbose_name='guidance')),
                        ('max_marks', models.DecimalField(decimal_places=2, max_digits=6, validators=[django.core.validators.MinValueValidator(Decimal('0.5'))])),
                        ('position', models.PositiveSmallIntegerField(default=0)),
                    ],
                    options={
                        'verbose_name': 'rubric criterion',
                        'verbose_name_plural': 'rubric criteria',
                        'db_table': 'hackathon_criterion',
                        'ordering': ['round', 'position', 'id'],
                    },
                ),
                migrations.CreateModel(
                    name='Assignment',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('source', models.CharField(choices=[('website', 'Allocated on the website'), ('import', 'Imported from Excel'), ('random', 'Allocated randomly')], default='website', max_length=20)),
                        ('remarks', models.TextField(blank=True)),
                        ('comments', models.JSONField(blank=True, default=dict, help_text="The round's comment prompts and the answers.")),
                        ('red_flags', models.JSONField(blank=True, default=list)),
                        ('self_score', models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True, verbose_name='student self-score')),
                        ('recommendation', models.CharField(blank=True, max_length=100)),
                        ('advance_anyway', models.BooleanField(default=False, verbose_name='recommend advancing anyway')),
                        ('submitted_at', models.DateTimeField(blank=True, help_text='Once submitted, the faculty member can no longer change the marks.', null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('faculty', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='assignments', to='access.eventjob')),
                        ('team', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='assignments', to='teams.team')),
                    ],
                    options={
                        'verbose_name': 'allocation',
                        'db_table': 'hackathon_assignment',
                        'ordering': ['round', 'faculty', 'team__name'],
                    },
                ),
                migrations.CreateModel(
                    name='MarkChange',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('kind', models.CharField(choices=[('changed', 'Marks changed'), ('reopened', 'Marksheet reopened')], default='changed', max_length=20)),
                        ('changed_at', models.DateTimeField(default=django.utils.timezone.now)),
                        ('reason', models.CharField(max_length=500)),
                        ('before', models.JSONField(blank=True, default=dict, help_text='Criterion label to marks, before.')),
                        ('after', models.JSONField(blank=True, default=dict, help_text='Criterion label to marks, after.')),
                        ('assignment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='changes', to='judging.assignment')),
                        ('changed_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                    ],
                    options={
                        'verbose_name': 'mark change',
                        'db_table': 'hackathon_markchange',
                        'ordering': ['-changed_at'],
                    },
                ),
                migrations.CreateModel(
                    name='Round',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('name', models.CharField(max_length=100)),
                        ('position', models.PositiveSmallIntegerField(default=1, verbose_name='order')),
                        ('opens_at', models.DateTimeField(blank=True, help_text='Marking opens. Empty: closed.', null=True)),
                        ('closes_at', models.DateTimeField(blank=True, help_text='Marking closes. Empty: stays open once opened.', null=True)),
                        ('results_published_at', models.DateTimeField(blank=True, help_text='When set, each team can see its own marks for this round.', null=True)),
                        ('focus', models.TextField(blank=True, help_text='What this round is about, shown to faculty.', verbose_name='focus')),
                        ('suggested_questions', models.TextField(blank=True, help_text='Questions faculty can ask, shown on the marksheet.')),
                        ('total_marks', models.DecimalField(decimal_places=2, default=100, help_text="The criteria's max marks should add up to this.", max_digits=6, verbose_name='round total')),
                        ('weight', models.DecimalField(blank=True, decimal_places=2, help_text='Share of the weighted total, e.g. 0.25. All rounds together make 1.', max_digits=4, null=True)),
                        ('min_total', models.DecimalField(blank=True, decimal_places=2, help_text='Optional: the average total a team needs to go to the next round.', max_digits=6, null=True, verbose_name='advance with at least')),
                        ('key_min_band', models.CharField(blank=True, max_length=40, verbose_name='key criterion at least')),
                        ('allow_override', models.BooleanField(default=False, verbose_name='evaluators may recommend advancing anyway')),
                        ('comment_prompts', models.JSONField(blank=True, default=list, help_text='One prompt per line, filled in by faculty for each team.')),
                        ('rubric_unlocked', models.BooleanField(default=False, editable=False, help_text='An admin unlocked the rubric after marks exist.')),
                        ('release_marks_at', models.DateTimeField(blank=True, help_text='Teams see their own marks for this round automatically from this time.', null=True, verbose_name='show marks to students from')),
                        ('event', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='rounds', to='events.event')),
                        ('key_criterion', models.ForeignKey(blank=True, help_text='Optional: a criterion that must reach a band to advance.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='judging.criterion')),
                    ],
                    options={
                        'db_table': 'hackathon_round',
                        'ordering': ['event', 'position', 'id'],
                    },
                ),
                migrations.CreateModel(
                    name='CriterionEvent',
                    fields=[
                        ('pgh_id', models.AutoField(primary_key=True, serialize=False)),
                        ('pgh_created_at', models.DateTimeField(auto_now_add=True)),
                        ('pgh_label', models.TextField(help_text='The event label.')),
                        ('id', models.BigIntegerField()),
                        ('label', models.CharField(max_length=200)),
                        ('tag', models.CharField(blank=True, help_text='A short tag, e.g. Q3.', max_length=60)),
                        ('strong_text', models.TextField(blank=True, verbose_name='strong looks like')),
                        ('weak_text', models.TextField(blank=True, verbose_name='weak looks like')),
                        ('description', models.CharField(blank=True, help_text='What faculty should look for. Shown next to the marks box.', max_length=500, verbose_name='guidance')),
                        ('max_marks', models.DecimalField(decimal_places=2, max_digits=6, validators=[django.core.validators.MinValueValidator(Decimal('0.5'))])),
                        ('position', models.PositiveSmallIntegerField(default=0)),
                        ('pgh_context', models.ForeignKey(db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='pghistory.context')),
                        ('pgh_obj', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='events', to='judging.criterion')),
                        ('round', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='judging.round')),
                    ],
                    options={
                        'db_table': 'hackathon_criterionevent',
                        'abstract': False,
                    },
                ),
                migrations.AddField(
                    model_name='criterion',
                    name='round',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='criteria', to='judging.round'),
                ),
                migrations.CreateModel(
                    name='AssignmentEvent',
                    fields=[
                        ('pgh_id', models.AutoField(primary_key=True, serialize=False)),
                        ('pgh_created_at', models.DateTimeField(auto_now_add=True)),
                        ('pgh_label', models.TextField(help_text='The event label.')),
                        ('id', models.BigIntegerField()),
                        ('source', models.CharField(choices=[('website', 'Allocated on the website'), ('import', 'Imported from Excel'), ('random', 'Allocated randomly')], default='website', max_length=20)),
                        ('remarks', models.TextField(blank=True)),
                        ('comments', models.JSONField(blank=True, default=dict, help_text="The round's comment prompts and the answers.")),
                        ('red_flags', models.JSONField(blank=True, default=list)),
                        ('self_score', models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True, verbose_name='student self-score')),
                        ('recommendation', models.CharField(blank=True, max_length=100)),
                        ('advance_anyway', models.BooleanField(default=False, verbose_name='recommend advancing anyway')),
                        ('submitted_at', models.DateTimeField(blank=True, help_text='Once submitted, the faculty member can no longer change the marks.', null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('faculty', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='access.eventjob')),
                        ('pgh_context', models.ForeignKey(db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='pghistory.context')),
                        ('pgh_obj', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='events', to='judging.assignment')),
                        ('team', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='teams.team')),
                        ('round', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='judging.round')),
                    ],
                    options={
                        'db_table': 'hackathon_assignmentevent',
                        'abstract': False,
                    },
                ),
                migrations.AddField(
                    model_name='assignment',
                    name='round',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='assignments', to='judging.round'),
                ),
                migrations.CreateModel(
                    name='RoundEvent',
                    fields=[
                        ('pgh_id', models.AutoField(primary_key=True, serialize=False)),
                        ('pgh_created_at', models.DateTimeField(auto_now_add=True)),
                        ('pgh_label', models.TextField(help_text='The event label.')),
                        ('id', models.BigIntegerField()),
                        ('name', models.CharField(max_length=100)),
                        ('position', models.PositiveSmallIntegerField(default=1, verbose_name='order')),
                        ('opens_at', models.DateTimeField(blank=True, help_text='Marking opens. Empty: closed.', null=True)),
                        ('closes_at', models.DateTimeField(blank=True, help_text='Marking closes. Empty: stays open once opened.', null=True)),
                        ('results_published_at', models.DateTimeField(blank=True, help_text='When set, each team can see its own marks for this round.', null=True)),
                        ('focus', models.TextField(blank=True, help_text='What this round is about, shown to faculty.', verbose_name='focus')),
                        ('suggested_questions', models.TextField(blank=True, help_text='Questions faculty can ask, shown on the marksheet.')),
                        ('total_marks', models.DecimalField(decimal_places=2, default=100, help_text="The criteria's max marks should add up to this.", max_digits=6, verbose_name='round total')),
                        ('weight', models.DecimalField(blank=True, decimal_places=2, help_text='Share of the weighted total, e.g. 0.25. All rounds together make 1.', max_digits=4, null=True)),
                        ('min_total', models.DecimalField(blank=True, decimal_places=2, help_text='Optional: the average total a team needs to go to the next round.', max_digits=6, null=True, verbose_name='advance with at least')),
                        ('key_min_band', models.CharField(blank=True, max_length=40, verbose_name='key criterion at least')),
                        ('allow_override', models.BooleanField(default=False, verbose_name='evaluators may recommend advancing anyway')),
                        ('comment_prompts', models.JSONField(blank=True, default=list, help_text='One prompt per line, filled in by faculty for each team.')),
                        ('rubric_unlocked', models.BooleanField(default=False, editable=False, help_text='An admin unlocked the rubric after marks exist.')),
                        ('release_marks_at', models.DateTimeField(blank=True, help_text='Teams see their own marks for this round automatically from this time.', null=True, verbose_name='show marks to students from')),
                        ('event', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='events.event')),
                        ('key_criterion', models.ForeignKey(blank=True, db_constraint=False, help_text='Optional: a criterion that must reach a band to advance.', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='judging.criterion')),
                        ('pgh_context', models.ForeignKey(db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='pghistory.context')),
                        ('pgh_obj', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='events', to='judging.round')),
                    ],
                    options={
                        'db_table': 'hackathon_roundevent',
                        'abstract': False,
                    },
                ),
                migrations.CreateModel(
                    name='RoundOutcome',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('advanced', models.BooleanField()),
                        ('decided_at', models.DateTimeField(default=django.utils.timezone.now)),
                        ('decided_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('round', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='outcomes', to='judging.round')),
                        ('team', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='outcomes', to='teams.team')),
                    ],
                    options={
                        'db_table': 'hackathon_roundoutcome',
                    },
                ),
                migrations.CreateModel(
                    name='RoundOutcomeEvent',
                    fields=[
                        ('pgh_id', models.AutoField(primary_key=True, serialize=False)),
                        ('pgh_created_at', models.DateTimeField(auto_now_add=True)),
                        ('pgh_label', models.TextField(help_text='The event label.')),
                        ('id', models.BigIntegerField()),
                        ('advanced', models.BooleanField()),
                        ('decided_at', models.DateTimeField(default=django.utils.timezone.now)),
                        ('decided_by', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to=settings.AUTH_USER_MODEL)),
                        ('pgh_context', models.ForeignKey(db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='pghistory.context')),
                        ('pgh_obj', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='events', to='judging.roundoutcome')),
                        ('round', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='judging.round')),
                        ('team', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='teams.team')),
                    ],
                    options={
                        'db_table': 'hackathon_roundoutcomeevent',
                        'abstract': False,
                    },
                ),
                migrations.CreateModel(
                    name='RubricSettings',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('bands', models.JSONField(default=list, help_text='Highest first: name and the lowest percentage, e.g. Strong from 85%.')),
                        ('red_flags', models.JSONField(blank=True, default=list)),
                        ('self_score_max', models.PositiveSmallIntegerField(blank=True, default=50, help_text="Empty: faculty don't record a self-score.", null=True, verbose_name='student self-score out of')),
                        ('guidance', models.TextField(blank=True, help_text='Shown at the top of every faculty marksheet.')),
                        ('eliminate_teams', models.BooleanField(default=False, help_text="Off: every team goes through every round. On: after each round an admin confirms which teams go on, using the round's advance rule; the others stop.", verbose_name='teams are eliminated between rounds')),
                        ('recommendations', models.JSONField(blank=True, default=list)),
                        ('event', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='rubric_settings', to='events.event')),
                    ],
                    options={
                        'db_table': 'hackathon_rubricsettings',
                    },
                ),
                migrations.CreateModel(
                    name='Score',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('rating', models.PositiveSmallIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(5)], verbose_name='stars')),
                        ('marks', models.DecimalField(decimal_places=2, max_digits=6)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('assignment', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='scores', to='judging.assignment')),
                        ('criterion', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='scores', to='judging.criterion')),
                    ],
                    options={
                        'db_table': 'hackathon_score',
                    },
                ),
                migrations.CreateModel(
                    name='ScoreEvent',
                    fields=[
                        ('pgh_id', models.AutoField(primary_key=True, serialize=False)),
                        ('pgh_created_at', models.DateTimeField(auto_now_add=True)),
                        ('pgh_label', models.TextField(help_text='The event label.')),
                        ('id', models.BigIntegerField()),
                        ('rating', models.PositiveSmallIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(5)], verbose_name='stars')),
                        ('marks', models.DecimalField(decimal_places=2, max_digits=6)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('assignment', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='judging.assignment')),
                        ('criterion', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', related_query_name='+', to='judging.criterion')),
                        ('pgh_context', models.ForeignKey(db_constraint=False, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='pghistory.context')),
                        ('pgh_obj', models.ForeignKey(db_constraint=False, on_delete=django.db.models.deletion.DO_NOTHING, related_name='events', to='judging.score')),
                    ],
                    options={
                        'db_table': 'hackathon_scoreevent',
                        'abstract': False,
                    },
                ),
                migrations.AddConstraint(
                    model_name='round',
                    constraint=models.UniqueConstraint(fields=('event', 'position'), name='round_position_unique_per_event'),
                ),
                migrations.AddConstraint(
                    model_name='round',
                    constraint=models.CheckConstraint(condition=models.Q(('opens_at__isnull', True), ('closes_at__isnull', True), ('closes_at__gt', models.F('opens_at')), _connector='OR'), name='round_closes_after_opens'),
                ),
                migrations.AddConstraint(
                    model_name='criterion',
                    constraint=models.CheckConstraint(condition=models.Q(('max_marks__gt', 0)), name='hackathon_criterion_max_positive'),
                ),
                migrations.AddConstraint(
                    model_name='assignment',
                    constraint=models.UniqueConstraint(fields=('round', 'faculty', 'team'), name='allocation_unique'),
                ),
                migrations.AddConstraint(
                    model_name='roundoutcome',
                    constraint=models.UniqueConstraint(fields=('round', 'team'), name='one_outcome_per_team_round'),
                ),
                migrations.AddConstraint(
                    model_name='score',
                    constraint=models.UniqueConstraint(fields=('assignment', 'criterion'), name='hackathon_score_unique'),
                ),
                migrations.AddConstraint(
                    model_name='score',
                    constraint=models.CheckConstraint(condition=models.Q(('marks__gte', 0)), name='hackathon_score_not_negative'),
                ),
                migrations.AddConstraint(
                    model_name='score',
                    constraint=models.CheckConstraint(condition=models.Q(('rating__isnull', True), models.Q(('rating__gte', 1), ('rating__lte', 5)), _connector='OR'), name='hackathon_score_rating_1_to_5'),
                ),
            ],
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='round',
            trigger=pgtrigger.compiler.Trigger(name='insert_insert', sql=pgtrigger.compiler.UpsertTriggerSql(func='INSERT INTO "hackathon_roundevent" ("allow_override", "closes_at", "comment_prompts", "event_id", "focus", "id", "key_criterion_id", "key_min_band", "min_total", "name", "opens_at", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "position", "release_marks_at", "results_published_at", "rubric_unlocked", "suggested_questions", "total_marks", "weight") VALUES (NEW."allow_override", NEW."closes_at", NEW."comment_prompts", NEW."event_id", NEW."focus", NEW."id", NEW."key_criterion_id", NEW."key_min_band", NEW."min_total", NEW."name", NEW."opens_at", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."position", NEW."release_marks_at", NEW."results_published_at", NEW."rubric_unlocked", NEW."suggested_questions", NEW."total_marks", NEW."weight"); RETURN NULL;', hash='f2036ce586d4623fad07796d22245eadc6ef956d', operation='INSERT', pgid='pgtrigger_insert_insert_bacc7', table='hackathon_round', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='round',
            trigger=pgtrigger.compiler.Trigger(name='update_update', sql=pgtrigger.compiler.UpsertTriggerSql(condition='WHEN (OLD.* IS DISTINCT FROM NEW.*)', func='INSERT INTO "hackathon_roundevent" ("allow_override", "closes_at", "comment_prompts", "event_id", "focus", "id", "key_criterion_id", "key_min_band", "min_total", "name", "opens_at", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "position", "release_marks_at", "results_published_at", "rubric_unlocked", "suggested_questions", "total_marks", "weight") VALUES (NEW."allow_override", NEW."closes_at", NEW."comment_prompts", NEW."event_id", NEW."focus", NEW."id", NEW."key_criterion_id", NEW."key_min_band", NEW."min_total", NEW."name", NEW."opens_at", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."position", NEW."release_marks_at", NEW."results_published_at", NEW."rubric_unlocked", NEW."suggested_questions", NEW."total_marks", NEW."weight"); RETURN NULL;', hash='cc688001653dc7156cb3cbcd396cde573b8829f1', operation='UPDATE', pgid='pgtrigger_update_update_36af4', table='hackathon_round', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='criterion',
            trigger=pgtrigger.compiler.Trigger(name='insert_insert', sql=pgtrigger.compiler.UpsertTriggerSql(func='INSERT INTO "hackathon_criterionevent" ("description", "id", "label", "max_marks", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "position", "round_id", "strong_text", "tag", "weak_text") VALUES (NEW."description", NEW."id", NEW."label", NEW."max_marks", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."position", NEW."round_id", NEW."strong_text", NEW."tag", NEW."weak_text"); RETURN NULL;', hash='e354816b32c39d64898e23153bb7256d4160efc5', operation='INSERT', pgid='pgtrigger_insert_insert_8ee08', table='hackathon_criterion', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='criterion',
            trigger=pgtrigger.compiler.Trigger(name='update_update', sql=pgtrigger.compiler.UpsertTriggerSql(condition='WHEN (OLD.* IS DISTINCT FROM NEW.*)', func='INSERT INTO "hackathon_criterionevent" ("description", "id", "label", "max_marks", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "position", "round_id", "strong_text", "tag", "weak_text") VALUES (NEW."description", NEW."id", NEW."label", NEW."max_marks", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."position", NEW."round_id", NEW."strong_text", NEW."tag", NEW."weak_text"); RETURN NULL;', hash='0a14a3e82f0f5f1b9082b904b5b2cc686502d69b', operation='UPDATE', pgid='pgtrigger_update_update_463fa', table='hackathon_criterion', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='assignment',
            trigger=pgtrigger.compiler.Trigger(name='insert_insert', sql=pgtrigger.compiler.UpsertTriggerSql(func='INSERT INTO "hackathon_assignmentevent" ("advance_anyway", "comments", "created_at", "faculty_id", "id", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "recommendation", "red_flags", "remarks", "round_id", "self_score", "source", "submitted_at", "team_id", "updated_at") VALUES (NEW."advance_anyway", NEW."comments", NEW."created_at", NEW."faculty_id", NEW."id", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."recommendation", NEW."red_flags", NEW."remarks", NEW."round_id", NEW."self_score", NEW."source", NEW."submitted_at", NEW."team_id", NEW."updated_at"); RETURN NULL;', hash='e09a902e57ff1f586de69d20780fda15adee3eb2', operation='INSERT', pgid='pgtrigger_insert_insert_aa701', table='hackathon_assignment', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='assignment',
            trigger=pgtrigger.compiler.Trigger(name='update_update', sql=pgtrigger.compiler.UpsertTriggerSql(condition='WHEN (OLD.* IS DISTINCT FROM NEW.*)', func='INSERT INTO "hackathon_assignmentevent" ("advance_anyway", "comments", "created_at", "faculty_id", "id", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "recommendation", "red_flags", "remarks", "round_id", "self_score", "source", "submitted_at", "team_id", "updated_at") VALUES (NEW."advance_anyway", NEW."comments", NEW."created_at", NEW."faculty_id", NEW."id", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."recommendation", NEW."red_flags", NEW."remarks", NEW."round_id", NEW."self_score", NEW."source", NEW."submitted_at", NEW."team_id", NEW."updated_at"); RETURN NULL;', hash='8c327d7e88c3210a1f0a97224bb3530e3c7eab85', operation='UPDATE', pgid='pgtrigger_update_update_55624', table='hackathon_assignment', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='roundoutcome',
            trigger=pgtrigger.compiler.Trigger(name='insert_insert', sql=pgtrigger.compiler.UpsertTriggerSql(func='INSERT INTO "hackathon_roundoutcomeevent" ("advanced", "decided_at", "decided_by_id", "id", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "round_id", "team_id") VALUES (NEW."advanced", NEW."decided_at", NEW."decided_by_id", NEW."id", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."round_id", NEW."team_id"); RETURN NULL;', hash='7548b7399138668f64cc6017a43a19d7b9042b19', operation='INSERT', pgid='pgtrigger_insert_insert_f98e4', table='hackathon_roundoutcome', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='roundoutcome',
            trigger=pgtrigger.compiler.Trigger(name='update_update', sql=pgtrigger.compiler.UpsertTriggerSql(condition='WHEN (OLD.* IS DISTINCT FROM NEW.*)', func='INSERT INTO "hackathon_roundoutcomeevent" ("advanced", "decided_at", "decided_by_id", "id", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "round_id", "team_id") VALUES (NEW."advanced", NEW."decided_at", NEW."decided_by_id", NEW."id", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."round_id", NEW."team_id"); RETURN NULL;', hash='10a3022271e548ab38c8f582f258a87d15705bee', operation='UPDATE', pgid='pgtrigger_update_update_fc7a4', table='hackathon_roundoutcome', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='score',
            trigger=pgtrigger.compiler.Trigger(name='insert_insert', sql=pgtrigger.compiler.UpsertTriggerSql(func='INSERT INTO "hackathon_scoreevent" ("assignment_id", "criterion_id", "id", "marks", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "rating", "updated_at") VALUES (NEW."assignment_id", NEW."criterion_id", NEW."id", NEW."marks", _pgh_attach_context(), NOW(), \'insert\', NEW."id", NEW."rating", NEW."updated_at"); RETURN NULL;', hash='0647c80efcbd0942f060caebf0cabc017ffb0b4a', operation='INSERT', pgid='pgtrigger_insert_insert_155a5', table='hackathon_score', when='AFTER')),
        ),
        pgtrigger.migrations.AddTrigger(
            model_name='score',
            trigger=pgtrigger.compiler.Trigger(name='update_update', sql=pgtrigger.compiler.UpsertTriggerSql(condition='WHEN (OLD.* IS DISTINCT FROM NEW.*)', func='INSERT INTO "hackathon_scoreevent" ("assignment_id", "criterion_id", "id", "marks", "pgh_context_id", "pgh_created_at", "pgh_label", "pgh_obj_id", "rating", "updated_at") VALUES (NEW."assignment_id", NEW."criterion_id", NEW."id", NEW."marks", _pgh_attach_context(), NOW(), \'update\', NEW."id", NEW."rating", NEW."updated_at"); RETURN NULL;', hash='b32c92d57eb2b326044fcb1c1756cd548f85e02c', operation='UPDATE', pgid='pgtrigger_update_update_18c40', table='hackathon_score', when='AFTER')),
        ),
        migrations.RunSQL(MOVE_CONTENT_TYPES.format("judging", "hackathon"), MOVE_CONTENT_TYPES.format("hackathon", "judging")),
    ]
