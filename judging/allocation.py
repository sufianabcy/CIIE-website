"""Who marks which team. Only this file gives a judge a team, and takes one away.

There are several ways to pair judges and teams: by hand, shared out by the website, copied from another round, or read from an
Excel sheet. They differ only in the pairs that they ask for. Which of those are allowed is the same for all of them (Rules).
"""

import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from django.db import transaction

from access.models import EventJob
from teams.models import Team, TeamMember, team_number_order

from .models import Assignment
from .rubric import eligible_team_ids, eligible_teams, sheets_of

BY_HAND, FROM_A_SHEET, SHARED_OUT = Assignment.Source.WEBSITE, Assignment.Source.IMPORT, Assignment.Source.RANDOM


class AllocationError(Exception):
    """Why nobody was given a team, in words for the page."""


# --- Who may mark which team ------------------------------------------------------------------------


class Rules:
    """Which judges may mark which teams in a round. What it takes to know that is fetched once, for all of them."""

    def __init__(self, round_):
        event = round_.event
        self.round, self.still_in = round_, eligible_team_ids(round_)
        self.members = set(TeamMember.objects.filter(team__event=event).values_list("registration__person", "team"))
        self.volunteers = set(event.jobs.volunteers().active().values_list("person", "rooms"))

    def is_in(self, team) -> bool:
        """Whether this team goes through the round."""
        return self.still_in is None or team.pk in self.still_in

    def why_never(self, judge, team) -> str:
        """Why this judge marks this team in no round at all ("they mentor this team"), or ""."""
        if team.mentor_id == judge.person_id:
            return "they mentor this team"
        if (judge.person_id, team.pk) in self.members:
            return "they are in this team"
        if team.room_id and (judge.person_id, team.room_id) in self.volunteers:
            return f"they volunteer in {team.room.name}, where they take the attendance of this team"
        return ""

    def why_not(self, judge, team) -> str:
        return self.why_never(judge, team) or ("" if self.is_in(team) else f"it did not go on to {self.round.name}")


@dataclass(frozen=True)
class Refused:
    """A team that a judge doesn't get, and why."""

    judge: EventJob
    team: Team
    why: str

    def __str__(self):
        return f"{self.judge} does not get {self.team.name}: {self.why}."


# --- Giving teams, and taking them away -------------------------------------------------------------


@transaction.atomic
def give(round_, pairs, source, rules=None) -> tuple[int, list[Refused]]:
    """Give judges teams in a round. pairs: [(judge, team)]. Returns how many of these are new, and the ones that aren't allowed.
    What the judges have already stays as it is."""
    rules, there, new, refused = rules or Rules(round_), set(round_.assignments.values_list("faculty", "team")), [], []
    for judge, team in pairs:
        if {judge.event_id, team.event_id} != {round_.event_id}:
            raise ValueError("The round, the judge and the team belong to different events.")
        if (judge.pk, team.pk) in there:
            continue
        if why := rules.why_not(judge, team):
            refused.append(Refused(judge, team, why))
            continue
        there.add((judge.pk, team.pk))
        new.append(Assignment(round=round_, faculty=judge, team=team, source=source))
    Assignment.objects.bulk_create(new, ignore_conflicts=True)  # someone else may give the same team in the same moment
    return len(new), refused


@transaction.atomic
def take_away(sheets, with_marks=False) -> tuple[int, int]:
    """Take the teams of these mark sheets away from their judges: (how many went, how many stay because the judge has begun with
    them). with_marks: those go too, and the marks with them."""
    begun = set() if with_marks else set(sheets.begun().values_list("pk", flat=True))
    going = set(sheets.values_list("pk", flat=True)) - begun
    Assignment.objects.filter(pk__in=going).delete()
    return len(going), len(begun)


@transaction.atomic
def give_teams(round_, judges, teams) -> tuple[int, list[Refused]]:
    """Each of these judges marks each of these teams. AllocationError says why nothing was given: at a hackathon, all the teams
    that a judge marks in one round are in one room."""
    if not judges or not teams:
        raise AllocationError("Tick at least one faculty member and at least one team.")
    if round_.event.is_hackathon:
        _keep_to_one_room(round_, judges, teams)
    return give(round_, [(judge, team) for team in teams for judge in judges], BY_HAND)


def _keep_to_one_room(round_, judges, teams) -> None:
    rooms = {team.room for team in teams}
    if len(rooms) > 1:
        names = ", ".join(sorted(map(_name_of, rooms)))
        raise AllocationError(f"Pick teams from one room: one faculty member judges one room per round. You picked teams in {names}.")
    elsewhere = (round_.assignments.filter(faculty__in=judges).exclude(team__room=rooms.pop())
                 .select_related("faculty__person", "team__room").first())
    if elsewhere:
        raise AllocationError(
            f"{elsewhere.faculty} already judges in {_name_of(elsewhere.team.room)} in {round_}. One faculty member judges one room "
            "per round; remove that allocation first, or pick teams in that room.")


def _name_of(room) -> str:
    return room.name if room else "no room"


@transaction.atomic
def set_teams(judge, round_, teams) -> list[Team]:
    """Make these the teams that a judge marks in a round, less the ones they never mark. Returns the teams that stay although they
    aren't among these, because the judge has begun with them."""
    others = round_.assignments.filter(faculty=judge).exclude(team__in=teams)
    stay = [sheet.team for sheet in others.begun().select_related("team")]
    take_away(others)
    give(round_, [(judge, team) for team in teams], BY_HAND)
    return stay


@transaction.atomic
def copy_teams(round_, to) -> int:
    """In the round "to", the judges get the teams that they have in this one, as far as those go on to it. Returns how many."""
    rules, sheets = Rules(to), round_.assignments.filter(faculty__is_active=True).select_related("faculty__person", "team__room")
    return give(to, [(sheet.faculty, sheet.team) for sheet in sheets if rules.is_in(sheet.team)], SHARED_OUT, rules)[0]


# --- Sharing the teams out --------------------------------------------------------------------------


@dataclass
class Shared:
    """What came of sharing out."""

    given: int = 0
    short: list[Team] = field(default_factory=list)  # the teams that still have fewer judges than they should
    refused: list[Refused] = field(default_factory=list)  # who doesn't mark a team of their own group
    groups: list[list[EventJob]] = field(default_factory=list)  # the judges who stay together, one by one or more
    idle: list[list[EventJob]] = field(default_factory=list)  # the groups that have no team in the first of the rounds


class _Sharing:
    """Who has which teams in a round, while the rest of them is given out."""

    def __init__(self, round_, judges):
        self.round, self.rules = round_, Rules(round_)
        self.has = defaultdict(set)  # {team: its judges}
        self.many, self.room = Counter(), {}  # {judge: how many teams they have}, and the room of the last one
        self.pairs = []
        for sheet in sheets_of(round_).filter(faculty__in=judges).select_related("team"):
            self._note(sheet.faculty_id, sheet.team)

    def _note(self, judge_id, team) -> None:
        self.has[team.pk].add(judge_id)
        self.many[judge_id] += 1
        self.room[judge_id] = team.room_id

    def _allowed(self, group, team) -> list[EventJob]:
        return [judge for judge in group if not self.rules.why_never(judge, team)]

    def best(self, team, groups, known=frozenset(), most=None) -> list:
        """The groups that can take this team, the best one first: whoever knows it from another round (known: their ids), then a
        group in which everyone may mark it, then the one with the fewest teams. most: a group takes no more teams than this, all
        from one room, and one that has begun is filled up first."""

        def load(group) -> int:
            return max(self.many[judge.pk] for judge in group)

        def ids(group) -> set[int]:
            return {judge.pk for judge in group}

        def can_take_it(group) -> bool:
            if self.has[team.pk] & ids(group) or not self._allowed(group, team):
                return False
            return not most or not load(group) or (load(group) < most and self.room[group[0].pk] == team.room_id)

        def order(group) -> tuple:
            return (not known & ids(group), len(self._allowed(group, team)) < len(group), -load(group) if most else load(group),
                    random.random())

        return sorted(filter(can_take_it, groups), key=order)

    def put(self, team, group) -> None:
        self.pairs += [(judge, team) for judge in group]
        for judge in self._allowed(group, team):
            self._note(judge.pk, team)

    def save(self) -> tuple[int, list[Refused]]:
        return give(self.round, self.pairs, SHARED_OUT, self.rules)


@transaction.atomic
def share_out(rounds, per_team: int, *, in_groups=False, most: int | None = None, again=False) -> Shared:
    """Give the teams judges until each has this many in each of these rounds. What a judge has already stays.

    Everyone gets about as many teams. In a later round, whoever has a team in the first one comes first. in_groups: the judges
    stay together in groups of this many, and a team without judges gets one whole group (again: one with judges too, on top).
    most: a group gets no more teams than this, all from one room.
    """
    judges = list(rounds[0].event.jobs.judges().active().select_related("person"))
    shared, known = Shared(), {}
    for round_ in rounds:
        sharing = _Sharing(round_, judges)
        if not shared.groups:
            shared.groups = _groups(judges, per_team, sharing.has.values()) if in_groups else [[judge] for judge in judges]
        for team in _hard_ones_first(round_, shared.groups, sharing.rules, by_room=bool(most)):
            has = sharing.has[team.pk]
            wanted = max(per_team - len(has), 0) if not in_groups else 1 if again or not has else 0
            chosen = sharing.best(team, shared.groups, known.get(team.pk, frozenset()), most)[:wanted]
            for group in chosen:
                sharing.put(team, group)
            if len(chosen) < wanted and team not in shared.short:
                shared.short.append(team)
        if round_ == rounds[0]:
            shared.idle = [group for group in shared.groups if not any(sharing.many[judge.pk] for judge in group)]
        known = {**{team: frozenset(has) for team, has in sharing.has.items() if has}, **known}
        given, refused = sharing.save()
        shared.given += given
        shared.refused += [one for one in refused if one not in shared.refused]
    shared.short.sort(key=team_number_order)
    return shared


def _groups(judges, size, together) -> list[list[EventJob]]:
    """The judges in groups of this many. Those who mark a team together already (together: the ids of the judges of each team) stay
    in one group, and whoever is left over joins a group too."""
    free, groups = {judge.pk: judge for judge in random.sample(judges, len(judges))}, []
    for panel in together:
        if len(panel) >= size and panel <= free.keys():
            groups.append([free.pop(pk) for pk in sorted(panel)])
    rest = list(free.values())
    if new := len(rest) // size:
        groups += [rest[n::new] for n in range(new)]
    elif groups:
        for judge in rest:
            min(groups, key=len).append(judge)
    elif rest:
        groups = [rest]
    return groups


def _hard_ones_first(round_, groups, rules, by_room) -> list[Team]:
    """The teams of a round in the order in which they get their judges. The ones that some judges never mark come first, while
    there is a choice. by_room: room by room and by their numbers, or else in any order."""
    teams = list(eligible_teams(round_).select_related("room", "event"))
    random.shuffle(teams)

    def easy(team) -> int:
        return sum(not any(rules.why_never(judge, team) for judge in group) for group in groups)

    return sorted(teams, key=lambda team: (team.room is None, _name_of(team.room), easy(team), team_number_order(team)) if by_room else easy(team))


@transaction.atomic
def pass_on(judge, rounds) -> Shared:
    """For a judge who can't come: each team that they haven't begun with goes to the judge with the fewest teams who may mark it."""
    others = [[other] for other in judge.event.jobs.judges().active().exclude(pk=judge.pk).select_related("person")]
    shared = Shared()
    for round_ in rounds:
        theirs = sheets_of(round_).filter(faculty=judge)
        teams = [sheet.team for sheet in theirs.exclude(pk__in=theirs.begun()).select_related("team__room")]
        take_away(theirs)
        sharing = _Sharing(round_, [one for one, in others])
        for team in sorted(teams, key=lambda team: len(sharing.best(team, others))):  # the ones that few may mark come first
            if best := sharing.best(team, others):
                sharing.put(team, best[0])
            elif team not in shared.short:
                shared.short.append(team)
        shared.given += sharing.save()[0]
    return shared


# --- What to look at --------------------------------------------------------------------------------


def without_a_judge(round_):
    """The teams that go through this round and that nobody marks in it."""
    judged = Assignment.objects.filter(round=round_, faculty__is_active=True)
    return eligible_teams(round_).exclude(pk__in=judged.values("team"))


def two_rooms(event) -> list[str]:
    """At a hackathon, the judges whose teams are in more than one room in one round: an Excel sheet or a move can do that."""
    rooms = defaultdict(set)
    if event.is_hackathon:
        for sheet in Assignment.objects.filter(round__event=event).select_related("round", "faculty__person", "team__room"):
            rooms[sheet.round, sheet.faculty].add(_name_of(sheet.team.room))
    return sorted(f"{judge} judges in {len(theirs)} rooms in {round_}: {', '.join(sorted(theirs))}."
                  for (round_, judge), theirs in rooms.items() if len(theirs) > 1)


def not_theirs_any_more(event) -> list[str]:
    """The judges who got a team first, and then became its mentor, a member of it or a volunteer in its room."""
    found = []
    for round_ in event.rounds.all():
        rules = Rules(round_)
        for sheet in round_.assignments.select_related("faculty__person", "team__room").order_by("faculty__person__full_name", "team__name"):
            if why := rules.why_never(sheet.faculty, sheet.team):
                found.append(f"{sheet.faculty} should not mark {sheet.team.name} in {round_}: {why}.")
    return found


# --- Volunteers -------------------------------------------------------------------------------------


class RoomsRefused(Exception):
    """Why someone can't look after these rooms, in words for the page."""


def set_volunteer_rooms(job, rooms) -> None:
    """The rooms that a volunteer looks after. They take attendance there, so they never judge a team in one of them."""
    judged = (Assignment.objects.filter(round__event=job.event, faculty__person=job.person, team__room__in=rooms)
              .order_by("team__room__name", "team__name").values_list("team__name", "team__room__name").distinct())
    if judged:
        raise RoomsRefused(" ".join(f"{job.person.display_name} judges {team} in {room}, so they can't volunteer there." for team, room in judged))
    job.rooms.set(rooms)
