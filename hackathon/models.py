"""What only a hackathon has: the detail fields, the uploads of an event, and whether the faculty are here. Also the requests
of those who want to be faculty.

Who organises, helps, judges and mentors is in access.EventJob. The teams are in teams/models.py, and the judging in
judging/models.py.
"""

import pghistory
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


@pghistory.track()
class FacultyRequest(models.Model):
    """Someone who signed up asks to be faculty. They get nothing until an admin approves."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for an admin"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    person = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="faculty_requests")
    full_name = models.CharField("name", max_length=150)
    employee_id = models.CharField("employee ID", max_length=50)
    department = models.CharField(max_length=150)
    designation = models.CharField(max_length=100, help_text="For example Assistant Professor.")
    phone = models.CharField(max_length=20)
    event = models.ForeignKey(
        "events.Event", null=True, blank=True, on_delete=models.SET_NULL, related_name="faculty_requests",
        verbose_name="hackathon to judge", help_text="Optional. Approving adds them as faculty there.",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    note = models.CharField("note to them", max_length=500, blank=True, help_text="Sent in the email when you decide.")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["status", "-created_at"]
        verbose_name = "faculty request"
        constraints = [
            models.UniqueConstraint(
                fields=["person"], condition=Q(status="pending"), name="one_pending_faculty_request_per_person"
            ),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.get_status_display()})"

    def duplicates(self) -> list:
        """Other accounts that already look like this faculty member (same email or employee ID)."""
        from people.finder import listed_with, owners_of, taken_by

        others = [taken_by("employee_id", self.employee_id, besides=self.person)]
        for email in (self.person.email, self.person.kl_email):
            others += owners_of(email) + listed_with(email)
        return list({p.pk: p for p in others if p and p.pk != self.person_id}.values())


class FieldDefinition(models.Model):
    """One student or faculty detail field for one hackathon: built-in (stored on the person) or custom."""

    class AppliesTo(models.TextChoices):
        STUDENT = "student", "Students"
        FACULTY = "faculty", "Faculty"

    class Kind(models.TextChoices):
        TEXT = "text", "Short text"
        LONG_TEXT = "long_text", "Long text"
        NUMBER = "number", "Number"
        EMAIL = "email", "Email"
        PHONE = "phone", "Phone"
        DATE = "date", "Date"
        YES_NO = "yes_no", "Yes or no"
        CHOICE = "choice", "One choice"

    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="detail_fields")
    applies_to = models.CharField(max_length=20, choices=AppliesTo.choices)
    key = models.SlugField(max_length=50, help_text="Permanent ID, used in exports.")
    label = models.CharField(max_length=150)
    kind = models.CharField("type", max_length=20, choices=Kind.choices, default=Kind.TEXT)
    required = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField("order", default=0)
    choices = models.JSONField(default=list, blank=True, help_text="For one-choice fields.")
    builtin = models.CharField(
        max_length=30, blank=True, help_text="Set for the built-in fields stored on the person (name, email, ...)."
    )

    class Meta:
        ordering = ["applies_to", "position", "id"]
        constraints = [models.UniqueConstraint(fields=["event", "applies_to", "key"], name="detail_field_key_unique")]

    def __str__(self):
        return self.label

    @property
    def always_required(self) -> bool:
        return self.builtin in ("name", "email")


class PersonDetails(models.Model):
    """Custom field values for one person at one hackathon."""

    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="person_details")
    person = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="hackathon_details")
    values = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["event", "person"], name="person_details_unique")]


class ImportUpload(models.Model):
    """An uploaded Excel file going through the import steps (match columns, check rows, import)."""

    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=20)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    filename = models.CharField(max_length=255)
    content = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)
    mapping = models.JSONField(default=dict, blank=True, help_text="Target field to column index, as last chosen.")
    sheet_name = models.CharField(max_length=100, blank=True, help_text="Empty: the first sheet.")
    constants = models.JSONField(default=dict, blank=True, help_text="Fields not in the sheet, with one value for every row.")
    header_row = models.PositiveIntegerField(default=0, help_text="1-based row holding the column names. 0: the first non-empty row.")
    result = models.JSONField(default=dict, blank=True, help_text="Summary and skipped rows, once imported.")
    imported_at = models.DateTimeField(null=True, blank=True)
    options = models.JSONField(default=dict, blank=True, help_text="Choices on the column step, e.g. how teams are formed.")


class ImportMapping(models.Model):
    """The last column matching used for one kind of upload at one hackathon, to pre-fill the next one."""

    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=20)
    mapping = models.JSONField(default=dict, help_text="Target field to Excel header text.")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["event", "kind"], name="import_mapping_unique")]


@pghistory.track()
class Attendance(models.Model):
    """One attendance mark for a team or a faculty member in a round. Undone marks stay, with who and why."""

    round = models.ForeignKey("judging.Round", on_delete=models.CASCADE, related_name="attendance")
    team = models.ForeignKey("teams.Team", null=True, blank=True, on_delete=models.CASCADE, related_name="attendance")
    faculty = models.ForeignKey("access.EventJob", null=True, blank=True, on_delete=models.CASCADE, related_name="attendance")
    present = models.BooleanField()
    members_present = models.JSONField(default=list, blank=True, help_text="Registration IDs of members ticked present.")
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    marked_at = models.DateTimeField(default=timezone.now)
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    undo_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-marked_at"]
        constraints = [
            models.CheckConstraint(
                condition=(Q(team__isnull=False) & Q(faculty__isnull=True)) | (Q(team__isnull=True) & Q(faculty__isnull=False)),
                name="attendance_team_or_faculty",
            ),
            models.UniqueConstraint(fields=["round", "team"], condition=Q(undone_at__isnull=True, team__isnull=False), name="one_live_team_attendance"),
            models.UniqueConstraint(fields=["round", "faculty"], condition=Q(undone_at__isnull=True, faculty__isnull=False), name="one_live_faculty_attendance"),
        ]
