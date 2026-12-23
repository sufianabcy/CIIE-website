"""Whoever has no place at an event any more is in no team there. Until now, someone who gave their place back stayed in it."""

from django.db import migrations


def take_out(apps, schema_editor):
    members = apps.get_model("hackathon", "TeamMember").objects
    gone = members.filter(registration__status="cancelled")
    led = list(gone.filter(is_leader=True).values_list("team", flat=True))
    gone.delete()
    for team in led:
        longest_there = members.filter(team=team).order_by("pk").first()
        if longest_there:
            longest_there.is_leader = True
            longest_there.save(update_fields=["is_leader"])


class Migration(migrations.Migration):

    dependencies = [("hackathon", "0023_volunteer_rooms"), ("registrations", "0002_email_and_release")]

    operations = [migrations.RunPython(take_out, migrations.RunPython.noop)]
