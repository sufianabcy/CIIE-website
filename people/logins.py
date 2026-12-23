"""Emailing login details (an email and a temporary password) to faculty and students, and keeping count.

Each email is an OutboxEmail of kind LOGIN tied to the person, so "has this person been sent their login?"
is answered from the outbox: no extra table. The temporary password is never stored; the mailer blanks the
email's body once it is sent. People change it at their first sign-in, and get a code by themselves when they
forget it, so login details normally go to each person once.
"""

from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.dateformat import format as date_format

from mailer.letters import Button, Facts, send_letter
from mailer.models import OutboxEmail

from .models import Person
from .navigation import with_next
from .services import has_own_password, issue_temp_password

TEMP_PASSWORD_DAYS = 7
# A second click within this time does nothing, so a double-click never sends two different passwords.
JUST_SENT = timedelta(minutes=5)


@dataclass
class LoginState:
    """Where one person stands with their login details."""

    code: str  # no_email, own_password, sent, queued, failed, temp_only, never
    label: str
    times_sent: int = 0
    last_at: object = None

    @property
    def done(self) -> bool:
        """Already has a way to sign in: their own password, or login details sent or on the way."""
        return self.code in ("own_password", "sent", "queued")

    @property
    def tag(self) -> str:
        return {"own_password": "tag-green", "sent": "tag-green", "failed": "tag-red"}.get(self.code, "")


def login_states(people) -> dict[int, LoginState]:
    """{person id: LoginState} for these people, from their login emails in the outbox."""
    people = list(people)
    emails = {}
    for person_id, status, created, sent in (
        OutboxEmail.objects.filter(kind=OutboxEmail.Kind.LOGIN, person__in=people)
        .order_by("created_at").values_list("person_id", "status", "created_at", "sent_at")
    ):
        count = emails.get(person_id, (0,))[0]
        emails[person_id] = (count + 1, status, sent or created)
    states = {}
    for p in people:
        count, status, at = emails.get(p.pk, (0, "", None))
        if has_own_password(p):
            state = LoginState("own_password", "Has set their own password", count, at)
        elif not p.email:
            state = LoginState("no_email", "No email", count, at)
        elif status == OutboxEmail.Status.SENT:
            state = LoginState("sent", f"Sent {date_format(timezone.localtime(at), 'j M')}", count, at)
        elif status in (OutboxEmail.Status.QUEUED, OutboxEmail.Status.SENDING):
            state = LoginState("queued", "Waiting to send", count, at)
        elif status == OutboxEmail.Status.FAILED:
            state = LoginState("failed", "Failed to send", count, at)
        elif p.has_usable_password():
            state = LoginState("temp_only", "Not emailed (Excel password)", count, at)
        else:
            state = LoginState("never", "Not sent", count, at)
        states[p.pk] = state
    return states


def _home(event, role) -> str:
    """The page that someone goes to after they have signed in with these details."""
    if role == "student" and event is not None and event.has("teams"):
        return reverse("my_hackathon" if event.is_hackathon else "own_team", args=[event.slug])
    return reverse("my_events")


def _what_they_see(event, role) -> str:
    if role == "faculty":
        return "Once signed in, My events takes you to the teams you mark."
    if role == "staff":
        return "Once signed in, My events shows what you do at each event."
    if event is None or not event.has("teams"):
        return ""
    room = ", room" if event.has("rooms") else ""
    return f"Once signed in you can see your team{room}, round timings and, once released, your marks."


def send_login_details(person: Person, *, event=None, role="student") -> bool:
    """Give this person a new temporary password and email it with their login. False if not sent.

    role: "student", "faculty" (judges) or "staff" (organisers, volunteers and mentors), for the line on what they find inside.
    Not sent when they have no email or were sent one moments ago (a double-click).
    """
    with transaction.atomic():
        person = Person.objects.select_for_update().get(pk=person.pk)
        if not person.email or not person.is_active:
            return False
        recent = OutboxEmail.objects.filter(
            kind=OutboxEmail.Kind.LOGIN, person=person, created_at__gte=timezone.now() - JUST_SENT
        )
        if recent.exists():
            return False
        expires_at = timezone.now() + timedelta(days=TEMP_PASSWORD_DAYS)
        password = issue_temp_password(person, expires_at)
        login_id = [("Login ID", person.login_id)] if person.login_id else []
        until = date_format(timezone.localtime(expires_at), "j M Y, g:i A")
        return send_letter(
            person, f"{event.title}: your login details" if event else "your login details",
            f"Here are your login details for the {settings.CLUB_NAME} portal{f', for {event.title}' if event else ''}.",
            Facts([("Email", person.email), *login_id, ("Temporary password", password)]),
            Button("Sign in", with_next("signin", _home(event, role))),
            f"When you sign in you'll choose your own password straight away. The temporary one works until {until}.",
            _what_they_see(event, role),
            "Forgot your password later, or this one expired? Get a code on the sign-in page, then choose a new one.",
            kind=OutboxEmail.Kind.LOGIN,
        )
