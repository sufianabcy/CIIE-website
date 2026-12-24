import secrets

import pghistory
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from .blocks import BLOCKS

CLOSED_TO_REGISTRATION = "Participants are added by the organisers."


@pghistory.track()
class EventKind(models.Model):
    """A kind of event, such as an ideathon: the blocks that a new event of this kind starts with.

    Changing a kind changes the events that are made after it. The ones that are there already keep their blocks.
    """

    NORMAL = "normal"
    HACKATHON = "hackathon"

    name = models.CharField(max_length=60)
    slug = models.SlugField(max_length=20, unique=True, editable=False)
    summary = models.CharField("in one line", max_length=150, blank=True)
    blocks = models.JSONField(default=list, help_text="Names from events/blocks.py.")
    kl_only = models.BooleanField("KL students only", default=False)
    hours = models.PositiveSmallIntegerField("usual length in hours", null=True, blank=True)
    is_offered = models.BooleanField("offered for new events", default=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "name"]
        verbose_name = "kind of event"
        verbose_name_plural = "kinds of event"

    def __str__(self):
        return self.name


class EventQuerySet(models.QuerySet):
    def public(self):
        return self.filter(status=Event.Status.PUBLISHED, is_practice=False)

    def with_block(self, name):
        return self.filter(blocks__contains=[name])

    def waiting(self):
        """The events that an organiser wants to publish, and that an admin has to look at first."""
        return self.filter(status=Event.Status.DRAFT, asked_at__isnull=False).order_by("asked_at")

    def upcoming(self):
        return self.filter(ends_at__gte=timezone.now()).order_by("starts_at")

    def completed(self):
        return self.filter(ends_at__lt=timezone.now()).order_by("-starts_at")


def new_door_token() -> str:
    return secrets.token_urlsafe(16)


@pghistory.track(exclude=["seats_taken", "updated_at"])
class Event(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft (hidden)"
        PUBLISHED = "published", "Published"
        CANCELLED = "cancelled", "Cancelled"

    class Stage(models.TextChoices):
        """Where an event is: what its status, its dates and its sign-up say together."""

        DRAFT = "draft", "Draft"
        WAITING = "waiting", "Waiting for a yes"
        LISTED = "listed", "On the website"
        OPEN = "open", "Open"
        CLOSED = "closed", "Sign-up closed"
        FINISHED = "finished", "Finished"
        CANCELLED = "cancelled", "Cancelled"

    class Entry(models.TextChoices):
        """How people get a place at an event."""

        SIGN_UP = "signup", "Sign up on the website"
        WALK_IN = "walk_in", "Open for students"
        ADDED = "added", "Only people the organisers add"

    class ReportStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        READY = "ready", "Ready for sign-off"
        PUBLISHED = "published", "Published"

    title = models.CharField(max_length=200)
    slug = models.SlugField(
        "short link",
        max_length=80,
        unique=True,
        help_text="The event's own link: /e/<short link>/. Do not change it after posters go out.",
    )
    summary = models.CharField(max_length=300, blank=True, help_text="One line for the event card.")
    description = models.TextField(blank=True)
    venue = models.CharField(max_length=200, blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    registration_opens_at = models.DateTimeField(null=True, blank=True)
    registration_closes_at = models.DateTimeField(
        null=True, blank=True, help_text="Leave empty to keep registration open until the event ends."
    )
    seats = models.PositiveIntegerField(null=True, blank=True, help_text="Leave empty for no limit.")
    seats_taken = models.PositiveIntegerField(default=0, editable=False)
    kl_only = models.BooleanField("KL students only", default=False)
    earns_points = models.BooleanField("earns SIL points", default=False)
    points_note = models.CharField(max_length=200, blank=True)
    is_practice = models.BooleanField(
        "practice event",
        default=False,
        help_text="For rehearsals and training. Hidden from the public list and kept out of reports.",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    kind = models.ForeignKey(
        EventKind, to_field="slug", db_column="kind", default=EventKind.NORMAL, on_delete=models.PROTECT, related_name="events_of_kind"
    )
    blocks = models.JSONField(
        default=list, db_default=[], editable=False, help_text="What this event has: names from events/blocks.py."
    )
    asked_at = models.DateTimeField(
        "asked for a yes at", null=True, blank=True, editable=False,
        help_text="Set while a draft waits for an admin, who has to look at it before anyone else sees it.",
    )
    asked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="+"
    )
    sent_back_note = models.CharField(
        max_length=500, blank=True, db_default="", editable=False, help_text="What an admin wants changed first."
    )
    registration_enabled = models.BooleanField(
        "open for registration", default=True,
        help_text="Off: nobody can register on the site; organisers add participants (Excel, Add person, the hackathon page).",
    )
    walk_in = models.BooleanField(
        "open for students", default=False, db_default=False, editable=False,
        help_text="Nobody signs up. Whoever comes is put on the list with their ID number. It counts only while registration is off.",
    )
    show_jury_to_students = models.BooleanField(
        default=False, help_text="Hackathons: let each team see which faculty are judging them."
    )
    door_token = models.CharField(max_length=40, default=new_door_token, editable=False)
    form_version = models.PositiveIntegerField(default=1, editable=False)

    # Report fields, held as data so the report can only use what was collected.
    unit = models.CharField("organising unit", max_length=120, blank=True)
    academic_year = models.CharField(max_length=20, blank=True, help_text="For example 2026-27.")
    faculty_in_charge_name = models.CharField(max_length=150, blank=True)
    faculty_in_charge_id = models.CharField("faculty in charge ID", max_length=50, blank=True)
    student_lead_name = models.CharField(max_length=150, blank=True)
    student_lead_id = models.CharField("student lead ID", max_length=50, blank=True)
    time_slot = models.CharField(max_length=100, blank=True, help_text="As the report should show it.")
    report_status = models.CharField(
        max_length=20, choices=ReportStatus.choices, default=ReportStatus.DRAFT
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = EventQuerySet.as_manager()

    class Meta:
        ordering = ["starts_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(seats__isnull=True) | Q(seats_taken__lte=F("seats")),
                name="event_seats_never_overbooked",
            ),
            models.CheckConstraint(condition=Q(ends_at__gte=F("starts_at")), name="event_ends_after_start"),
        ]

    def __str__(self):
        return f"{self.title} (practice)" if self.is_practice else self.title

    def save(self, *args, **kwargs):
        self.blocks = self.blocks or self.kind.blocks  # an event without any takes those of its kind
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("event_detail", args=[self.slug])

    def clean(self):
        if self.starts_at and self.ends_at and self.ends_at < self.starts_at:
            raise ValidationError({"ends_at": "The event must end after it starts."})
        if self.seats is not None and self.pk:
            taken = Event.objects.filter(pk=self.pk).values_list("seats_taken", flat=True).first() or 0
            if self.seats < taken:
                raise ValidationError({"seats": f"{taken} seats are already taken. Seats cannot go below that."})

    @property
    def seats_left(self) -> int | None:
        if self.seats is None:
            return None
        return max(self.seats - self.seats_taken, 0)

    @property
    def is_full(self) -> bool:
        return self.seats is not None and self.seats_taken >= self.seats

    @property
    def is_draft(self) -> bool:
        """It is not on the website yet, so whoever only takes part in it doesn't see it or hear of it."""
        return self.status == self.Status.DRAFT

    @property
    def is_over(self) -> bool:
        return self.ends_at < timezone.now()

    @property
    def when(self) -> str:
        """"Sat 2 Jan 2027, 5:00 PM to 7:00 PM". Another day at the end is named too."""
        starts, ends = timezone.localtime(self.starts_at), timezone.localtime(self.ends_at)
        end = date_format(ends, "g:i A" if ends.date() == starts.date() else "D j M Y, g:i A")
        return f"{date_format(starts, 'D j M Y, g:i A')} to {end}"

    @property
    def entry(self) -> Entry:
        if self.registration_enabled:
            return self.Entry.SIGN_UP
        return self.Entry.WALK_IN if self.walk_in else self.Entry.ADDED

    @entry.setter
    def entry(self, entry):
        self.registration_enabled, self.walk_in = entry == self.Entry.SIGN_UP, entry == self.Entry.WALK_IN

    @property
    def is_walk_in(self) -> bool:
        """Anyone can just come, without signing up first."""
        return self.entry == self.Entry.WALK_IN

    @property
    def entries(self) -> list[Entry]:
        """The ways in that this event can have. People can just come where there is a list of names to put them on, and nothing
        that needs them before the day, such as a team or a pass."""
        can_just_come = self.has_name_lists and not self.has("teams") and not self.has("pass")
        possible = {self.Entry.SIGN_UP: self.has("signup"), self.Entry.WALK_IN: can_just_come, self.Entry.ADDED: True}
        return [entry for entry in possible if possible[entry]]

    def in_words(self, entry) -> tuple[str, str]:
        """A way in for the organisers: what it is, and what it means."""
        if entry == self.Entry.SIGN_UP:
            return f"{'KL students' if self.kl_only else 'Anyone'} can sign up on the website", "They take a place on the event's page."
        if entry == self.Entry.WALK_IN:
            who = "Any KL student" if self.kl_only else "Anyone"
            return entry.label, f"{who} can just come. Nobody signs up, and you type their ID numbers at the event."
        return self.Entry.ADDED.label, "You put them on the list before the event."

    @property
    def just_come(self) -> str:
        """What whoever wants to come to an event without sign-up has to know."""
        return f"You don't have to sign up. Just come, and say your KL ID{'' if self.kl_only else ' or your email'} at the door."

    @property
    def registration_closes(self):
        return self.registration_closes_at or self.ends_at

    def registration_state(self, site=None) -> tuple[bool, str]:
        """Whether registration is open now, and if not, why (for the page)."""
        from ops.models import SiteSettings

        now = timezone.now()
        if self.status == self.Status.CANCELLED:
            return False, "This event was cancelled."
        if self.is_walk_in:
            return False, "This event is over." if self.is_over else self.just_come
        if not self.registration_enabled:
            return False, CLOSED_TO_REGISTRATION
        if self.status != self.Status.PUBLISHED:
            return False, "Registration has not opened yet."
        if not (site or SiteSettings.load()).registration_open:
            return False, "Registration is paused for the moment. Please try again later."
        if self.registration_opens_at and now < self.registration_opens_at:
            local = timezone.localtime(self.registration_opens_at)
            return False, f"Registration opens {local:%d %b, %I:%M %p}."
        if now > self.registration_closes:
            return False, "Registration has closed."
        if self.is_full:
            return False, "All seats are taken."
        return True, ""

    @property
    def stage(self) -> Stage:
        if self.status == self.Status.CANCELLED:
            return self.Stage.CANCELLED
        if self.is_draft:
            return self.Stage.WAITING if self.asked_at else self.Stage.DRAFT
        if self.is_over:
            return self.Stage.FINISHED
        if self.registration_state()[0]:
            return self.Stage.OPEN
        return self.Stage.CLOSED if self.registration_enabled and timezone.now() > self.registration_closes else self.Stage.LISTED

    def has_answers(self) -> bool:
        return self.registrations.exists()

    @property
    def needs_kl_ids(self) -> bool:
        """Everyone who takes part has a KL ID, and it tells them apart in sheets and teams. Elsewhere an email will do."""
        return self.kl_only or self.is_hackathon

    def questions_asked(self):
        """The questions that someone who signs up has to answer."""
        return self.questions.filter(is_hidden=False) if self.has("questions") else self.questions.none()

    def has(self, block: str) -> bool:
        """Whether this event has that block (events/blocks.py)."""
        if block not in BLOCKS:
            raise ValueError(f"No such block: {block}")
        return block in self.blocks

    @property
    def has_name_lists(self) -> bool:
        """Names are ticked on a list of the whole event, or on one for each day or round. With rooms, attendance is taken
        room by room instead."""
        return self.has("names") and not self.has("rooms")

    @property
    def is_hackathon(self) -> bool:
        """Only for the looks and the words of the hackathon's own pages. What an event has is in its blocks."""
        return self.kind_id == EventKind.HACKATHON


@pghistory.track()
class Question(models.Model):
    """A registration question. It locks once anyone has registered.

    After that, only typo fixes to labels, new options and new optional
    questions are allowed; anything else would break past answers.
    """

    class Kind(models.TextChoices):
        SHORT_TEXT = "short_text", "Short answer"
        LONG_TEXT = "long_text", "Paragraph"
        CHOICE = "choice", "One choice"
        MULTI_CHOICE = "multi_choice", "Several choices"
        YES_NO = "yes_no", "Yes or no"
        NUMBER = "number", "Number"
        LINK = "link", "Link"

    CHOICE_KINDS = {Kind.CHOICE, Kind.MULTI_CHOICE}

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="questions")
    key = models.SlugField(
        "permanent ID",
        max_length=50,
        help_text="Used as the column name in exports. Never reused or changed.",
    )
    label = models.CharField(max_length=300)
    help_text = models.CharField(max_length=300, blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.SHORT_TEXT)
    options = models.JSONField(
        default=list, blank=True, help_text='For choice questions: a list such as ["CSE", "ECE"].'
    )
    required = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField(default=0)
    is_hidden = models.BooleanField(
        "hidden", default=False, help_text="Hide from the form. Past answers stay in exports."
    )
    added_in_version = models.PositiveIntegerField(default=1, editable=False)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(fields=["event", "key"], name="question_key_unique_per_event"),
        ]

    def __str__(self):
        return self.label

    def clean(self):
        errors = {}
        if self.kind in self.CHOICE_KINDS:
            if not isinstance(self.options, list) or not self.options:
                errors["options"] = "List the choices, for example [\"Yes\", \"No\"]."
            elif len({str(o).strip() for o in self.options}) != len(self.options):
                errors["options"] = "Each choice must be different."
        elif self.options:
            errors["options"] = "Only choice questions have options."
        errors.update(self.lock_errors())
        if errors:
            raise ValidationError(errors)

    def lock_errors(self) -> dict:
        """What this change would break, if the form is already locked."""
        if not self.event_id or not self.event.has_answers():
            return {}
        locked = "People have already registered, so"
        if not self.pk:
            if self.required:
                return {"required": f"{locked} a new question must be optional."}
            return {}
        before = Question.objects.get(pk=self.pk)
        errors = {}
        if self.key != before.key:
            errors["key"] = f"{locked} the permanent ID cannot change."
        if self.kind != before.kind:
            errors["kind"] = f"{locked} the type cannot change. Hide this question and add a new one."
        missing = [o for o in (before.options or []) if o not in (self.options or [])]
        if missing:
            errors["options"] = f"{locked} existing choices cannot be removed or renamed: {', '.join(map(str, missing))}."
        if self.required and not before.required:
            errors["required"] = f"{locked} an optional question cannot become required."
        return errors

    def save(self, *args, **kwargs):
        locked = self.event.has_answers()
        if locked and not self.pk:
            Event.objects.filter(pk=self.event_id).update(form_version=F("form_version") + 1)
            self.event.refresh_from_db(fields=["form_version"])
            self.added_in_version = self.event.form_version
        elif not self.pk:
            self.added_in_version = self.event.form_version
        elif locked:
            Event.objects.filter(pk=self.event_id).update(form_version=F("form_version") + 1)
        super().save(*args, **kwargs)
