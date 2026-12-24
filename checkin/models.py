import pgtrigger
from django.conf import settings
from django.db import models
from django.utils import timezone


class ScanLog(models.Model):
    """Every attempt at the door, including duplicates and "not found". Append-only."""

    class Outcome(models.TextChoices):
        CHECKED_IN = "checked_in", "Checked in"
        ALREADY = "already", "Already checked in"
        NOT_FOUND = "not_found", "Not found"
        WRONG_EVENT = "wrong_event", "Pass for another event"
        CANCELLED = "cancelled", "Registration cancelled"
        SEARCH = "search", "Search"

    event = models.ForeignKey("events.Event", on_delete=models.PROTECT, related_name="scan_logs")
    raw_input = models.CharField(max_length=200)
    outcome = models.CharField(max_length=20, choices=Outcome.choices)
    registration = models.ForeignKey(
        "registrations.Registration", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    gate = models.CharField(max_length=30, blank=True)
    device = models.CharField(max_length=200, blank=True)
    scanned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]
        triggers = [
            pgtrigger.Protect(
                name="scan_log_append_only", operation=pgtrigger.Update | pgtrigger.Delete
            ),
        ]

    def __str__(self):
        return f"{self.get_outcome_display()}: {self.raw_input}"
