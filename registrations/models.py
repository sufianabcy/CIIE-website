import secrets

import pghistory
from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone

# No 0/O, 1/I/L or U, so a code read aloud or typed from a screenshot is unambiguous.
PASS_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
PASS_LENGTH = 8


def new_pass_code() -> str:
    return "".join(secrets.choice(PASS_ALPHABET) for _ in range(PASS_LENGTH))


def normalise_pass_code(text: str) -> str | None:
    """Turn whatever was scanned or typed into a pass code, if it looks like one."""
    cleaned = "".join(ch for ch in (text or "").upper() if ch.isalnum())
    if len(cleaned) == PASS_LENGTH and all(ch in PASS_ALPHABET for ch in cleaned):
        return cleaned
    return None


def format_pass_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


class RegistrationQuerySet(models.QuerySet):
    def with_a_place(self):
        return self.filter(status=Registration.Status.CONFIRMED)

    def who_came(self):
        """The people somebody noted as here, on any list of the event (attendance/)."""
        return self.filter(pk__in=Registration.objects.filter(presences__is_here=True).values("pk"))


@pghistory.track()
class Registration(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmed"
        CANCELLED = "cancelled", "Cancelled"

    class Source(models.TextChoices):
        ONLINE = "online", "Registered online"
        WALK_IN = "walk_in", "Walk-in at the door"
        MANUAL = "manual", "Added at the door (said they registered)"
        IMPORT = "import", "Imported"

    # Walk-ins and door additions never take an online seat.
    SEAT_SOURCES = {Source.ONLINE, Source.IMPORT}

    event = models.ForeignKey("events.Event", on_delete=models.PROTECT, related_name="registrations")
    person = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="registrations"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CONFIRMED)
    pass_code = models.CharField(max_length=PASS_LENGTH, unique=True, default=new_pass_code, editable=False)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.ONLINE)
    answers = models.JSONField(default=dict, blank=True)
    form_version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    added_email_at = models.DateTimeField(
        null=True, blank=True, help_text="When the \"you've been added\" or confirmation email was queued. Sent once per person per event."
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    objects = RegistrationQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["event", "person"], name="one_registration_per_person_per_event"),
        ]
        indexes = [models.Index(fields=["event", "status"], name="registration_event_status_idx")]

    def __str__(self):
        return f"{self.person} at {self.event}"

    @property
    def pass_code_display(self) -> str:
        return format_pass_code(self.pass_code)

    @property
    def takes_seat(self) -> bool:
        return self.source in self.SEAT_SOURCES

    @property
    def is_confirmed(self) -> bool:
        return self.status == self.Status.CONFIRMED

    def get_pass_url(self):
        return reverse("pass", args=[self.pass_code])

    @property
    def home(self) -> dict:
        """The page that is about this person's place at the event, with the words and the icon for its button."""
        event = self.event
        if event.has("teams"):
            page, label = ("my_hackathon", "My hackathon") if event.is_hackathon else ("own_team", "My team")
            return {"url": reverse(page, args=[event.slug]), "label": label, "icon": "users"}
        if event.has("pass"):
            return {"url": self.get_pass_url(), "label": "Show my pass", "icon": "qr"}
        return {"url": event.get_absolute_url(), "label": "See the event", "icon": "calendar"}

    def get_home_url(self):
        return self.home["url"]

    @property
    def came(self) -> bool:
        """Whether somebody noted them as here, on any list of the event. Fetch presences first to ask it of many people."""
        return any(presence.is_here for presence in self.presences.all())

    @property
    def just_came(self) -> bool:
        """They are on the list only because they came: someone typed their ID number at an event that is open for students."""
        return self.source == self.Source.WALK_IN and self.event.is_walk_in

    @property
    def is_in_a_team(self) -> bool:
        return hasattr(self, "team_membership")

    @property
    def team(self):
        """Their team, or None."""
        return self.team_membership.team if self.is_in_a_team else None
