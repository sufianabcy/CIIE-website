"""Who is here: the list of names to tick on the day."""

from collections import defaultdict
from dataclasses import dataclass

from django.db.models import Prefetch
from django.db.models.functions import Lower

from events.selectors import places
from hackathon.models import Team, team_number_order
from registrations.models import Registration

from .models import CheckIn


@dataclass
class Group:
    """The people of one team, or everyone who is in none. Each of them has .tick, their check-in, or None while they aren't
    here."""

    team: Team | None
    people: list[Registration]

    @property
    def here(self) -> int:
        return sum(person.tick is not None for person in self.people)

    @property
    def total(self) -> int:
        return len(self.people)

    @property
    def complete(self) -> bool:
        return self.here == self.total


def how_many(event) -> dict[str, int]:
    """Of the people who have a place: how many are here, and how many there are."""
    people = places(event)
    return {"here": people.filter(pk__in=event.checkins.filter(undone_at=None).values("registration")).count(), "total": people.count()}


def names(event) -> list[Group]:
    """Everyone who has a place, by name, and team by team where the event has teams."""
    groups, teams = defaultdict(list), {}
    for person in _with_ticks(places(event)):
        team = _team_of(person) if event.has("teams") else None
        teams[team and team.pk] = team
        groups[team and team.pk].append(person)
    in_order = sorted(groups, key=lambda pk: (pk is None, team_number_order(teams[pk]) if pk else ()))
    return [Group(teams[pk], groups[pk]) for pk in in_order]


def group_of(event, registration) -> Group:
    """This person's team with everyone in it. Someone without a team is on their own."""
    team = _team_of(registration) if event.has("teams") else None
    return team_group(event, team) if team else Group(None, _with_ticks(event.registrations.filter(pk=registration.pk)))


def team_group(event, team) -> Group:
    return Group(team, _with_ticks(places(event).filter(team_membership__team=team)))


def _with_ticks(registrations) -> list[Registration]:
    here = Prefetch("checkins", CheckIn.objects.filter(undone_at=None).select_related("checked_in_by"), to_attr="ticks")
    people = list(registrations.select_related("person", "team_membership__team").prefetch_related(here).order_by(Lower("person__full_name"), "pk"))
    for person in people:
        person.tick = person.ticks[0] if person.ticks else None
    return people


def _team_of(registration) -> Team | None:
    membership = getattr(registration, "team_membership", None)
    return membership and membership.team
