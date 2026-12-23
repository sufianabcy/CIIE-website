"""The first kinds of event, and the blocks of the events that are there already: those of their kind."""

from django.db import migrations

SESSION = ["signup", "excel", "names", "certificates", "feedback", "report"]
IDEATHON = ["signup", "excel", "questions", "yes", "teams", "problems", "ideas", "names", "judges", "rounds", "winners", "certificates", "report"]
PITCHING = ["signup", "excel", "yes", "teams", "problems", "ideas", "names", "times", "judges", "rounds", "winners", "certificates", "report"]
HACKATHON = ["signup", "excel", "questions", "yes", "teams", "problems", "ideas", "names", "rooms", "times", "mentors", "judges", "rounds",
             "winners", "certificates", "report"]
NORMAL = ["signup", "questions", "pass", "names", "winners", "report"]

KINDS = [  # slug, name, in one line, KL only, offered, blocks
    ("session", "2-hour session", "A talk, a workshop or an activity.", True, True, SESSION),
    ("ideathon", "Ideathon", "Teams think up ideas, and judges choose the best.", False, True, IDEATHON),
    ("pitching", "Pitching", "Teams show their idea to judges, one after another.", True, True, PITCHING),
    ("hackathon", "Hackathon", "Teams build something, in rooms, with mentors and judges.", True, True, HACKATHON),
    ("normal", "Event", "Sign-up, a QR pass and check-in at the door.", False, False, NORMAL),
]


def make_kinds(apps, schema_editor):
    EventKind = apps.get_model("events", "EventKind")
    Event = apps.get_model("events", "Event")
    for position, (slug, name, summary, kl_only, is_offered, blocks) in enumerate(KINDS):
        EventKind.objects.create(slug=slug, name=name, summary=summary, kl_only=kl_only, is_offered=is_offered, blocks=blocks, position=position)
        Event.objects.filter(kind=slug).update(blocks=blocks)


def remove_kinds(apps, schema_editor):
    apps.get_model("events", "EventKind").objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0008_kinds_and_blocks'),
    ]

    operations = [migrations.RunPython(make_kinds, remove_kinds)]
