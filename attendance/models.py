"""Who came. An event has a list of names for all of it, or one for each day, each round or each classroom. Whoever somebody
looked for on a list has a Presence there: here, or not."""

import secrets
from datetime import timedelta

import pghistory
import pgtrigger
from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone


def new_token() -> str:
    return secrets.token_urlsafe(16)


@pghistory.track()
class AttendanceList(models.Model):
    """One list of who came.

    Everyone who takes attendance at the event ticks names on a list of the whole event, whenever they like. A classroom's
    list has a link of its own that works from opens_at to closes_at. After that it is final, and only admins change it.
    """

    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="attendance_lists")
    name = models.CharField(max_length=100, blank=True, help_text="For example After lunch. Empty for the only list of an event.")
    day = models.PositiveSmallIntegerField(null=True, blank=True, help_text="The day of the event it is for: 1 is the first.")
    round = models.ForeignKey(
        "hackathon.Round", null=True, blank=True, on_delete=models.SET_NULL, related_name="attendance_lists",
        help_text="It has only the teams that go on to this round.",
    )
    room = models.ForeignKey(
        "hackathon.Room", null=True, blank=True, on_delete=models.PROTECT, related_name="attendance_lists",
        help_text="It has only the teams in this classroom.",
    )
    token = models.CharField(max_length=40, unique=True, default=new_token, editable=False)
    opens_at = models.DateTimeField(null=True, blank=True)
    closes_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["event", "opens_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["event"], condition=Q(name="", room=None), name="one_nameless_list_per_event"),
            models.CheckConstraint(condition=Q(closes_at=None) | Q(closes_at__gt=F("opens_at")), name="attendance_list_closes_after_it_opens"),
            models.CheckConstraint(
                condition=Q(room=None) | Q(opens_at__isnull=False, closes_at__isnull=False), name="classroom_list_has_its_times"),
        ]

    def __str__(self):
        return f"{self.label} · {self.room.name}" if self.room_id else self.label

    def get_absolute_url(self):
        """The page where whoever comes gets a tick."""
        if self.room_id:
            return reverse("attendance_take", args=[self.token])
        return reverse("who_came_on", args=[self.event.slug, self.pk])

    @property
    def label(self) -> str:
        return self.round.name if self.round_id else self.name or "The whole event"

    @property
    def starts_at(self):
        """From when it is used, if that is known. A day or a round moves along when the event does."""
        if self.round_id:
            return self.round.opens_at
        return timezone.localtime(self.event.starts_at) + timedelta(days=self.day - 1) if self.day else self.opens_at

    # A classroom's list

    def is_open(self, now=None) -> bool:
        return self.opens_at <= (now or timezone.now()) < self.closes_at

    def is_final(self, now=None) -> bool:
        return self.closes_at is not None and self.closes_at <= (now or timezone.now())

    @property
    def state(self) -> str:
        now = timezone.now()
        return "open" if self.is_open(now) else "ended" if self.is_final(now) else "upcoming"


@pghistory.track()
class Presence(models.Model):
    """Whether someone is here, as it stands on one list: who said so last, and when. What was said before is in the change
    history."""

    class How(models.TextChoices):
        LIST = "list", "Ticked on the list"
        LINK = "link", "Marked with the link"
        LATE = "late", "Added by an admin (late)"
        CORRECTION = "correction", "Corrected by an admin"
        SCAN = "scan", "Scanned"
        SEARCH = "search", "Found by search"
        WALK_IN = "walk_in", "Walk-in"
        MANUAL_ADD = "manual_add", "Manual add"
        BACKFILL = "backfill", "Outage backfill"

    list = models.ForeignKey(AttendanceList, on_delete=models.CASCADE, related_name="presences")
    registration = models.ForeignKey("registrations.Registration", on_delete=models.PROTECT, related_name="presences")
    team = models.ForeignKey(
        "hackathon.Team", null=True, blank=True, on_delete=models.SET_NULL, related_name="presences",
        help_text="The one they were in at that moment.",
    )
    is_here = models.BooleanField("here")
    how = models.CharField(max_length=20, choices=How.choices)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(default=timezone.now)
    gate = models.CharField(max_length=30, blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-at"]
        constraints = [models.UniqueConstraint(fields=["list", "registration"], name="one_presence_per_person_per_list")]
        triggers = [pgtrigger.Protect(name="presence_never_deleted", operation=pgtrigger.Delete)]

    def __str__(self):
        return f"{self.registration.person}: {'here' if self.is_here else 'not here'} ({self.list})"


@pghistory.track()
class ChangeRequest(models.Model):
    """Whoever took attendance in a classroom asks an admin to change it, once the list is final."""

    class Kind(models.TextChoices):
        LATE = "late", "Missed: the student arrived late"
        WRONG = "wrong", "Marked wrongly"
        DETAILS = "details", "Wrong details submitted"

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for an admin"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    list = models.ForeignKey(AttendanceList, on_delete=models.CASCADE, related_name="requests")
    registration = models.ForeignKey("registrations.Registration", on_delete=models.PROTECT, related_name="change_requests")
    kind = models.CharField("what happened", max_length=20, choices=Kind.choices)
    want_here = models.BooleanField("should be marked present", default=True)
    note = models.CharField(max_length=500, blank=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    requested_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ["status", "-requested_at"]
