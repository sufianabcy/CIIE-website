"""Teams, the people in them, what they work on, and the rooms they sit in.

Someone who takes part is in one team of an event at most. Whoever isn't in one yet is "not in a team": nobody ever gets a
made-up team of their own.

The tables of the rooms, the teams and their members were made when these were still part of the hackathon app, and they keep
the names they got there.
"""

import re

import pghistory
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Func, Q, Value
from django.db.models.functions import Lower, Trim


def clean_team_name(name) -> str:
    """A team name as stored: no spaces at the ends and single spaces inside. Compared ignoring case."""
    return " ".join(str(name or "").split())


def shorter(text, most) -> str:
    """A line that is too long for its column, cut after a whole word: "A very long title…"."""
    return text if len(text) <= most else f"{text[:most - 1].rsplit(' ', 1)[0]}…"


def clean_team_number(value) -> str:
    """A team number as stored: trimmed, and "7.0" (an Excel number cell read as text) becomes "7"."""
    text = " ".join(str(value if value is not None else "").split())
    if re.fullmatch(r"\d+\.0+", text):
        text = text.split(".", 1)[0]
    return text


def team_number_order(team) -> tuple:
    """Sort key: numbered teams first, by number (2 before 10), then the rest by name."""
    number = team.number or ""
    return (not number, int(number) if number.isdigit() else float("inf"), number.lower(), team.name.lower())


# The same normalisation in SQL, so the database itself refuses "Team  A" next to "team a".
TEAM_NAME_KEY = Lower(Trim(Func(F("name"), Value(r"\s+"), Value(" "), Value("g"), function="REGEXP_REPLACE")))


ROOM_CODE = re.compile(r"^([A-Z]+)(\d+)(\d\d)$")


def clean_room_code(code: str) -> str:
    """Upper-case, no spaces or dashes: " l-502 " -> "L502"."""
    return re.sub(r"[\s-]+", "", code or "").upper()


def parse_room_code(code: str):
    """Letters = block, last two digits = room, digits between = floor: L502 -> ("L", "5", "02"), L1002 -> ("L", "10", "02").

    None if it isn't letters followed by at least three digits.
    """
    match = ROOM_CODE.match(clean_room_code(code))
    return (match.group(1), str(int(match.group(2))), match.group(3)) if match else None


@pghistory.track()
class TeamRules(models.Model):
    """How teams work at one event. An event without rules of its own goes by the defaults (selectors.rules_of)."""

    event = models.OneToOneField("events.Event", on_delete=models.CASCADE, related_name="team_rules")
    smallest = models.PositiveSmallIntegerField("smallest team", default=1, help_text="1 if someone may come alone.")
    largest = models.PositiveSmallIntegerField("largest team", default=6, help_text="Everyone in the team, with its leader.")
    people_make_teams = models.BooleanField(
        "people make their own teams", default=True,
        help_text="Off: only the organisers put people in teams. Teams also lock by themselves once the judges have theirs.",
    )
    problems_from = models.DateTimeField("teams see the problems from", null=True, blank=True, help_text="Empty: right away.")
    ideas_until = models.DateTimeField(
        "teams can pick a problem and send in their idea until", null=True, blank=True, help_text="Empty: until the event is over."
    )

    class Meta:
        verbose_name = verbose_name_plural = "team rules"
        constraints = [
            models.CheckConstraint(condition=Q(smallest__gte=1, largest__gte=F("smallest")), name="team_sizes_make_sense"),
        ]

    def __str__(self):
        return f"Teams of {self.size}"

    @property
    def size(self) -> str:
        """"2 to 4", or "3" where every team is as big."""
        return f"{self.smallest}" if self.smallest == self.largest else f"{self.smallest} to {self.largest}"


@pghistory.track()
class Problem(models.Model):
    """Something to solve. The organisers of an event make the list, and each team picks one from it.

    selectors.problems_of fetches how many teams have picked each one, as .picked.
    """

    event = models.ForeignKey("events.Event", on_delete=models.CASCADE, related_name="problems")
    position = models.PositiveSmallIntegerField("number", default=0)
    title = models.CharField(max_length=200)
    details = models.TextField(blank=True)
    most_teams = models.PositiveSmallIntegerField("how many teams can pick it", null=True, blank=True, help_text="Empty: as many as like.")

    class Meta:
        ordering = ["event", "position", "id"]

    def __str__(self):
        return f"{self.position}. {self.title}"

    @property
    def left(self) -> int | None:
        """How many more teams can pick it, or None where as many as like can."""
        return None if self.most_teams is None else max(self.most_teams - self.picked, 0)


@pghistory.track(meta={"db_table": "hackathon_roomevent"})
class Room(models.Model):
    event = models.ForeignKey("events.Event", on_delete=models.PROTECT, related_name="rooms")
    name = models.CharField("room number", max_length=100, help_text="For example L502: block L, floor 5, room 02.")
    building = models.CharField("building / notes", max_length=150, blank=True)
    capacity = models.PositiveIntegerField("max capacity (teams)", null=True, blank=True, help_text="How many teams fit. Used by the automatic room assignment.")
    block = models.CharField(max_length=20, blank=True, help_text="Read from the code; change it if the code doesn't follow the pattern.")
    floor = models.CharField(max_length=10, blank=True, help_text="Read from the code; change it if the code doesn't follow the pattern.")
    code_unread = models.BooleanField("code could not be read", default=False, editable=False)
    volunteers = models.ManyToManyField(
        "access.EventJob", blank=True, related_name="rooms",
        help_text="Who looks after this room. A volunteer sees only their rooms, and takes attendance only there.",
    )

    class Meta:
        db_table = "hackathon_room"
        ordering = ["event", "block", "floor", "name"]
        constraints = [models.UniqueConstraint("event", Lower("name"), name="room_name_unique_per_event")]

    def __str__(self):
        return self.name  # people see just the room number, like L502

    def save(self, *args, **kwargs):
        # Block and floor always come from the room number, so they can't drift from it.
        parsed = parse_room_code(self.name)
        if parsed:
            self.name = clean_room_code(self.name)
            self.block, self.floor = parsed[0], parsed[1]
        self.code_unread = parsed is None and not (self.block and self.floor)
        super().save(*args, **kwargs)


class TeamQuerySet(models.QuerySet):
    def with_an_idea(self):
        return self.exclude(project_title="", link="")


@pghistory.track(meta={"db_table": "hackathon_teamevent"})
class Team(models.Model):
    event = models.ForeignKey("events.Event", on_delete=models.PROTECT, related_name="teams")
    name = models.CharField(max_length=150)
    problem = models.ForeignKey(
        Problem, null=True, blank=True, on_delete=models.SET_NULL, related_name="teams", help_text="The one it picked from the list."
    )
    # Its idea, or its project at a hackathon.
    project_title = models.CharField(max_length=200, blank=True)
    project_description = models.TextField("project description / problem statement", blank=True)
    link = models.URLField("link to its slides", max_length=500, blank=True, db_default="")
    idea_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="+",
        help_text="Who in the team sent the idea in, or changed it last.",
    )
    idea_at = models.DateTimeField(null=True, blank=True, editable=False)
    number = models.CharField("team number", max_length=30, blank=True,
                              help_text="From the Team No column of the students Excel. Unique in this hackathon.")
    category = models.CharField(max_length=150, blank=True)
    room = models.ForeignKey(Room, null=True, blank=True, on_delete=models.SET_NULL, related_name="teams")
    mentor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="mentored_teams",
        help_text="A faculty member of this event. They can never be allocated to judge this team.",
    )
    mentor_name = models.CharField(
        max_length=150, blank=True, help_text="For a mentor who has no account, as written in the upload."
    )
    extra = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TeamQuerySet.as_manager()

    class Meta:
        db_table = "hackathon_team"
        ordering = ["event", "name"]
        constraints = [
            models.UniqueConstraint("event", TEAM_NAME_KEY, name="team_name_unique_per_event_normalised"),
            models.UniqueConstraint(fields=["event", "number"], condition=~Q(number=""), name="team_number_unique_per_event"),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = clean_team_name(self.name)
        self.number = clean_team_number(self.number)
        super().save(*args, **kwargs)

    @property
    def number_name(self) -> str:
        """The name an unnamed numbered team gets: "Team 7"."""
        return f"Team {self.number}" if self.number else ""

    @property
    def has_number_name(self) -> bool:
        return bool(self.number) and self.name.lower() == self.number_name.lower()

    def clean(self):
        if self.room_id and self.event_id and self.room.event_id != self.event_id:
            raise ValidationError({"room": "That room belongs to another event."})

    @property
    def has_idea(self) -> bool:
        return bool(self.project_title or self.link)

    @property
    def mentor_display(self) -> str:
        return self.mentor.display_name if self.mentor else self.mentor_name


@pghistory.track(meta={"db_table": "hackathon_teammemberevent"})
class TeamMember(models.Model):
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="members")
    # One registration is one person at one event, so this keeps a person in at most one team per event.
    registration = models.OneToOneField(
        "registrations.Registration", on_delete=models.PROTECT, related_name="team_membership"
    )
    is_leader = models.BooleanField("team leader", default=False)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "hackathon_teammember"
        ordering = ["team", "-is_leader", "registration__person__full_name"]
        verbose_name = "team member"
        constraints = [
            models.UniqueConstraint(fields=["team"], condition=Q(is_leader=True), name="one_leader_per_team"),
        ]

    def __str__(self):
        return f"{self.registration.person} in {self.team}"

    def clean(self):
        if self.team_id and self.registration_id and self.team.event_id != self.registration.event_id:
            raise ValidationError("The team and the registration belong to different events.")
