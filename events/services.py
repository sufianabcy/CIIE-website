"""Making events and changing them. Nothing else writes to the tables of this module."""

from django.apps import apps as global_apps

from .blocks import FIRST_KINDS


def ensure_kinds(apps=global_apps, **kwargs) -> None:
    """Runs after every migrate: a database without kinds of event gets the first ones, and an event without blocks (made by
    an older version of the website) gets those of its kind."""
    EventKind, Event = apps.get_model("events", "EventKind"), apps.get_model("events", "Event")
    if not EventKind.objects.exists():
        EventKind.objects.bulk_create(EventKind(position=position, **kind) for position, kind in enumerate(FIRST_KINDS))
    for kind in EventKind.objects.all():
        Event.objects.filter(kind=kind.slug, blocks=[]).update(blocks=kind.blocks)
