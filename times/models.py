"""When each team is on, and where."""

from datetime import timedelta

import pghistory
from django.db import models
from django.db.models import Q
from django.utils import timezone


@pghistory.track()
class TeamTime(models.Model):
    """One team's turn in one round. An event without judges has no rounds, so there a team has one turn at most.

    The teams with the same .where stand in one queue. selectors.py puts them in order, and planning.py works the times out.
    """

    team = models.ForeignKey("teams.Team", on_delete=models.CASCADE, related_name="times")
    round = models.ForeignKey("hackathon.Round", null=True, blank=True, on_delete=models.CASCADE, related_name="times")
    starts_at = models.DateTimeField()
    minutes = models.PositiveSmallIntegerField()
    place = models.CharField(max_length=100, blank=True, help_text="Empty: the team stays in its room.")

    class Meta:
        verbose_name = "time of a team"
        verbose_name_plural = "times of teams"
        ordering = ["starts_at", "place", "id"]
        constraints = [
            models.UniqueConstraint(fields=["team", "round"], nulls_distinct=False, name="one_time_per_team_and_round"),
            models.CheckConstraint(condition=Q(minutes__gte=1), name="time_of_a_team_has_a_length"),
        ]

    def __str__(self):
        return f"{self.team}, {timezone.localtime(self.starts_at):%d %b %I:%M %p}"

    @property
    def ends_at(self):
        return self.starts_at + timedelta(minutes=self.minutes)

    @property
    def where(self) -> str:
        """The place it goes to, or the room it sits in."""
        return self.place or (self.team.room.name if self.team.room else "")

    @property
    def is_over(self) -> bool:
        return self.ends_at <= timezone.now()

    @property
    def is_on(self) -> bool:
        return self.starts_at <= timezone.now() and not self.is_over
