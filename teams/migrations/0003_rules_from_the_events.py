"""How big a team is and whether people make their own came with every event so far. Events that keep to the defaults need no rules
of their own, so only the others get them."""

from django.db import migrations

SMALLEST, LARGEST = 1, 6  # where an event had none, or 0


def from_the_events(apps, schema_editor):
    Event, TeamRules = apps.get_model("events", "Event"), apps.get_model("teams", "TeamRules")
    own_rules = Event.objects.exclude(team_size_min=SMALLEST, team_size_max=LARGEST, students_form_teams=True).exclude(team_rules__isnull=False)
    for event in own_rules.only("team_size_min", "team_size_max", "students_form_teams"):
        smallest = event.team_size_min or SMALLEST
        TeamRules.objects.create(event_id=event.pk, smallest=smallest, largest=max(event.team_size_max or LARGEST, smallest),
                                 people_make_teams=event.students_form_teams)


def back_to_the_events(apps, schema_editor):
    Event = apps.get_model("events", "Event")
    for rules in apps.get_model("teams", "TeamRules").objects.all():
        Event.objects.filter(pk=rules.event_id).update(
            team_size_min=rules.smallest, team_size_max=rules.largest, students_form_teams=rules.people_make_teams)


class Migration(migrations.Migration):

    dependencies = [
        ("teams", "0002_rules_problems_and_ideas"),
    ]

    operations = [
        migrations.RunPython(from_the_events, back_to_the_events),
    ]
