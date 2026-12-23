"""Emails about an event itself: to the admins when it waits for a yes, to the organiser with the answer, and to everyone who
has a place when it is cancelled."""

from django.conf import settings
from django.urls import reverse

from mailer.services import enqueue_email
from people.models import Person

from .selectors import places


def _send(person, subject, *parts) -> None:
    """parts: the paragraphs between the greeting and the name of the club."""
    if person.email:
        text = "\n\n".join([f"Hi {person.display_name},", *[part for part in parts if part], f"{settings.CLUB_NAME} student team"])
        enqueue_email(to=person.email, subject=f"[{settings.CLUB_NAME}] {subject}", text=f"{text}\n", person=person)


def _about(event) -> str:
    return "\n".join(line for line in [f"{event.title} ({event.kind.name})", event.when, event.venue] if line)


def _page(name, event) -> str:
    return settings.SITE_URL + reverse(name, args=[event.slug])


def asked(event) -> None:
    for admin in Person.objects.admins().filter(is_active=True):
        _send(admin, f"Yes or no? {event.title}",
              f"{event.asked_by.display_name} wants to put this event on the website, and it needs an admin's yes first:",
              _about(event), f"Say yes, or send it back with a note:\n{_page('event_check', event)}")


def said_yes(event, organiser) -> None:
    _send(organiser, f"Yes! {event.title} is on the website", "An admin said yes. Everyone can see your event now:",
          f"{_about(event)}\n{_page('event_detail', event)}", f"Run it from here:\n{_page('event_home', event)}")


def sent_back(event, organiser) -> None:
    _send(organiser, f"Please change something first: {event.title}",
          "An admin looked at your event. Before it goes on the website, they want this changed:", event.sent_back_note,
          f"Change it, then ask again:\n{_page('event_check', event)}")


def cancelled(event, note="") -> None:
    for registration in places(event).select_related("person"):
        _send(registration.person, f"Cancelled: {event.title}", f"This event doesn't take place:\n{_about(event)}", note)
