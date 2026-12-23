"""Writing an email once for both of its versions, plain text and HTML in the colours of the website.

    send_letter(person, "You have a place", "You have a place at Rust & Go.", Facts([("Team", "Rocket")]), Button("My team", url))

The parts stand between the greeting and the name of the club, in this order: a text is a paragraph of its own. A part with
nothing in it is left out, so a letter can name every part it might have.
"""

from dataclasses import dataclass

from django.conf import settings
from django.template.loader import render_to_string

from .models import OutboxEmail
from .services import enqueue_email


@dataclass(frozen=True)
class Facts:
    """A few things to look up, such as when and where: [(what it is, what it says)]."""

    rows: list[tuple[str, str]]

    def __bool__(self):
        return bool(self.rows)

    def __str__(self):
        return "\n".join(f"{label}: {value}" for label, value in self.rows)


@dataclass(frozen=True)
class Button:
    """Something to open. path: one of our pages."""

    label: str
    path: str

    @property
    def url(self) -> str:
        return settings.SITE_URL + self.path

    def __str__(self):
        return f"{self.label}: {self.url}"


def send_letter(person, subject: str, *parts, kind: str = OutboxEmail.Kind.OTHER, dedupe_key: str | None = None) -> bool:
    """Put an email to someone in the queue. Nothing to send it to: False."""
    if not person.email:
        return False
    name, parts = person.full_name or "there", [part for part in parts if part]
    club, questions = f"{settings.CLUB_NAME} student team", settings.CLUB_CONTACT_EMAIL
    enqueue_email(
        to=person.email,
        subject=f"[{settings.CLUB_NAME}] {subject}",
        text="\n\n".join([f"Hi {name},", *map(str, parts), f"{club}\nQuestions: {questions}"]) + "\n",
        html=render_to_string("email/letter.html", {
            "name": name, "parts": parts, "club": club, "club_name": settings.CLUB_NAME, "questions": questions,
        }),
        kind=kind,
        person=person,
        dedupe_key=dedupe_key,
    )
    return True
