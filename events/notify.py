"""Emails about an event itself: to the admins when it waits for a yes, to the organiser with the answer, and to everyone who
has a place when it is cancelled."""

from django.urls import reverse

from mailer.letters import Button, Facts, send_letter
from people.models import Person

from .selectors import places


def _about(event) -> Facts:
    return Facts([("Event", f"{event.title} ({event.kind.name})"), ("When", event.when), *([("Where", event.venue)] if event.venue else [])])


def _page(label, name, event) -> Button:
    return Button(label, reverse(name, args=[event.slug]))


def asked(event) -> None:
    for admin in Person.objects.admins().filter(is_active=True):
        send_letter(admin, f"Yes or no? {event.title}",
                    f"{event.asked_by.display_name} wants to put this event on the website, and it needs an admin's yes first.",
                    _about(event), _page("Say yes, or send it back", "event_check", event))


def said_yes(event, organiser) -> None:
    send_letter(organiser, f"Yes! {event.title} is on the website", "An admin said yes. Everyone can see your event now.",
                _about(event), _page("Run your event", "event_home", event), _page("See it on the website", "event_detail", event))


def sent_back(event, organiser) -> None:
    send_letter(organiser, f"Please change something first: {event.title}",
                "An admin looked at your event. Before it goes on the website, they want this changed:", event.sent_back_note,
                _page("Change it, then ask again", "event_check", event))


def cancelled(event, note="") -> None:
    for registration in places(event).select_related("person"):
        send_letter(registration.person, f"Cancelled: {event.title}", "This event doesn't take place.", _about(event), note)
