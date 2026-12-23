"""Looking up who won what at an event, and who can win something there."""

from collections import Counter
from dataclasses import dataclass, field

from django.db.models import Count

from events.selectors import places

from .models import Result


@dataclass
class Prize:
    """One prize and who gets it. The prize of a team is kept as one result for each of its people."""

    name: str
    winner: str  # the name of the team, or of the one person
    is_team: bool
    results: list[Result] = field(default_factory=list)

    @property
    def people(self) -> list:
        return [result.registration.person for result in self.results]

    @property
    def is_shown(self) -> bool:
        """It is on the event's page."""
        return all(result.status == Result.Status.PUBLISHED for result in self.results)


def prizes(event, only_shown=False) -> list[Prize]:
    """The prizes of an event, the first one first."""
    results = event.results.select_related("registration__person", "registration__team_membership__team", "drafted_by")
    if only_shown:
        results = results.filter(status=Result.Status.PUBLISHED)
    results = list(results.annotate(in_team=Count("registration__team_membership__team__members"))
                   .order_by("rank", "position", "registration__person__full_name"))
    winning = Counter((result.rank, result.position, _team_of(result.registration)) for result in results)
    found = {}
    for result in results:
        team, person = _team_of(result.registration), result.registration.person
        everyone = team is not None and winning[result.rank, result.position, team] == result.in_team
        key = (result.rank, result.position, team if everyone else person)
        found.setdefault(key, Prize(result.position, team.name if everyone else person.display_name, is_team=everyone)).results.append(result)
    return list(found.values())


def entrants(event) -> dict[str, tuple[str, list]]:
    """Who can win something: {a key: (the name, the registrations)}. That is a team where people come in teams, and else
    everyone who has a place."""
    if not event.has("teams"):
        people = places(event).select_related("person").order_by("person__full_name")
        return {f"person-{one.pk}": (f"{one.person.display_name} {one.person.student_id or ''}".strip(), [one]) for one in people}
    teams = event.teams.prefetch_related("members__registration").order_by("name")
    return {f"team-{team.pk}": (team.name, [member.registration for member in team.members.all()]) for team in teams if team.members.all()}


def _team_of(registration):
    membership = getattr(registration, "team_membership", None)
    return membership and membership.team
