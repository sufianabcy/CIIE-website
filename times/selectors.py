"""Looking up when teams are on: everybody's times in a round, place by place, what doesn't fit, and the time of one team.

Where an event has no judges it has no rounds either: round_ is None then, and there is one set of times for the whole event.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from django.utils import timezone
from django.utils.formats import date_format

from hackathon.rubric import eligible_team_ids, eligible_teams, sheets_of
from hackathon.selectors import chosen_round
from teams.models import team_number_order
from teams.selectors import membership_of

from .models import TeamTime

CLASHES_SHOWN = 6


def rounds_with_times(event) -> list:
    """The rounds that teams have times in: all of them, or none at an event without judges."""
    return list(event.rounds.all()) if event.has("judges") else []


def round_to_plan(event, asked=None):
    """The round that a page about times shows: the one with this number, or else the one that is on or comes next."""
    return chosen_round(rounds_with_times(event), asked)


def times_in(event, round_):
    """The times of a round, the first one first. A team that didn't go on to it isn't among them, also when it got a time
    before that was decided."""
    times, still_in = TeamTime.objects.filter(team__event=event, round=round_).select_related("team__room", "round"), eligible_team_ids(round_)
    return times if still_in is None else times.filter(team__in=still_in)


def teams_to_plan(event, round_) -> list:
    """The teams that need a time in this round, by number and name. One that nobody is in needs none."""
    teams = eligible_teams(round_) if round_ else event.teams.all()
    return sorted(teams.exclude(members=None).select_related("room"), key=team_number_order)


def without_a_time(event, round_) -> list:
    planned = set(times_in(event, round_).values_list("team", flat=True))
    return [team for team in teams_to_plan(event, round_) if team.pk not in planned]


def judges_in(round_) -> dict[int, list]:
    """{team: the judges who mark it in this round, by name}"""
    judges = defaultdict(list)
    if round_:
        for sheet in sheets_of(round_).filter(faculty__is_active=True).select_related("faculty__person").order_by("faculty__person__full_name"):
            judges[sheet.team_id].append(sheet.faculty)
    return judges


# --- Place by place -------------------------------------------------------------------------------


@dataclass
class Turn:
    time: TeamTime
    judges: list
    free_from: datetime | None = None  # when the team before it was done, if nobody was on in between


@dataclass
class Queue:
    """The teams that are on in one place, one after another."""

    place: str
    turns: list[Turn] = field(default_factory=list)

    @property
    def starts_at(self) -> datetime:
        return self.turns[0].time.starts_at

    @property
    def ends_at(self) -> datetime:
        return max(turn.time.ends_at for turn in self.turns)


def queues(event, round_, rooms=None) -> list[Queue]:
    """rooms: only the teams of these, for a volunteer who looks after them."""
    judges, places = judges_in(round_), {}
    for time in times_in(event, round_):
        if rooms is not None and time.team.room_id not in rooms:
            continue
        queue = places.setdefault(time.where, Queue(time.where))
        ended = queue.ends_at if queue.turns else time.starts_at
        queue.turns.append(Turn(time, judges[time.team_id], ended if ended < time.starts_at else None))
    return sorted(places.values(), key=lambda queue: (not queue.place, queue.place.lower()))


def clashes(event, round_, queues) -> list[str]:
    """What an organiser should look at: a time outside the round or the event, two teams in one place, and a judge who would
    have to be with two teams at once. Teams that stay in their room are not in each other's way there."""
    found, by_judge = _outside(event, round_, queues) if queues else [], defaultdict(list)
    for queue in queues:
        found += _two_at_once(queue.place, [turn.time for turn in queue.turns if turn.time.place])
        for turn in queue.turns:
            for judge in turn.judges:
                by_judge[judge].append(turn.time)
    for judge, times in by_judge.items():
        found += _two_at_once(judge.person.display_name, sorted(times, key=lambda time: time.starts_at))
    more = len(found) - CLASHES_SHOWN
    return found if more <= 0 else [*found[:CLASHES_SHOWN], f"And {more} more like these."]


def _outside(event, round_, queues) -> list[str]:
    """The first team is on before it starts, or the last one after it is over."""
    starts, ends = min(queue.starts_at for queue in queues), max(queue.ends_at for queue in queues)
    opens, closes = (round_.opens_at, round_.closes_at) if round_ else (None, None)
    found, why = [], "Judges can give marks only while the round is open."
    if opens and starts < opens:
        found.append(f"{round_.name} opens on {_at(opens)}, but the first team is on at {_at(starts, opens)}. {why}")
    elif starts < event.starts_at:
        found.append(f"The event starts on {_at(event.starts_at)}, but the first team is on at {_at(starts, event.starts_at)}.")
    if closes and ends > closes:
        found.append(f"{round_.name} closes on {_at(closes)}, but the last team is on until {_at(ends, closes)}. {why}")
    elif ends > event.ends_at:
        found.append(f"The event ends on {_at(event.ends_at)}, but the last team is on until {_at(ends, event.ends_at)}.")
    return found


def _two_at_once(who, times) -> list[str]:
    """One line about it, or none. times: in order."""
    pairs, last = [], None
    for time in times:
        if last and time.starts_at < last.ends_at:
            pairs.append((last, time))
        last = max(last or time, time, key=lambda one: one.ends_at)
    if not pairs:
        return []
    more = f", and {len(pairs) - 1} more times" if len(pairs) > 2 else ", and one more time" if len(pairs) == 2 else ""
    return [f"{who} has two teams at once: {pairs[0][0].team} and {pairs[0][1].team}, at {_at(pairs[0][1].starts_at, pairs[0][0].starts_at)}{more}."]


def _at(moment, near=None) -> str:
    """"Sun 10 Jan, 10:20 AM", or only the time when near is on the same day."""
    local = timezone.localtime(moment)
    return date_format(local, "g:i A" if near and timezone.localtime(near).date() == local.date() else "D j M, g:i A")


# --- One team -------------------------------------------------------------------------------------


def times_of_each(event, teams) -> dict[int, dict]:
    """{the id of one of these teams: {a round, or None where there are none: when it is on in it}}, for the rounds in which it
    has a time. Each time says how many teams go before it from now on (.ahead)."""
    found = {team.pk: {} for team in teams}
    if not event.has("times"):
        return found
    for round_ in rounds_with_times(event) or [None]:
        times = list(times_in(event, round_))
        for own in times:
            if own.team_id in found:
                own.ahead = sum(time.where == own.where and time.starts_at < own.starts_at and not time.is_over for time in times)
                found[own.team_id][round_] = own
    return found


def times_of(team) -> dict:
    """The same for one team."""
    return times_of_each(team.event, [team])[team.pk]


def next_time(times) -> TeamTime | None:
    """Of the times of a team, the one that is on or comes next."""
    return min((time for time in times.values() if not time.is_over), key=lambda time: time.starts_at, default=None)


def next_time_of(registration) -> TeamTime | None:
    """When the team of whoever has this place at an event is on next, if it has a time."""
    member = membership_of(registration) if registration.event.has("times") else None
    if member is None:
        return None
    member.team.event = registration.event
    return next_time(times_of(member.team))


# --- One judge ------------------------------------------------------------------------------------


def by_time(event, round_, sheets) -> list:
    """The mark sheets of a judge in the order in which their teams are on, each with its .time. Those without one come last."""
    times = {time.team_id: time for time in times_in(event, round_)} if event.has("times") else {}
    for sheet in sheets:
        sheet.time = times.get(sheet.team_id)
    return sorted((sheet for sheet in sheets if sheet.time), key=lambda sheet: sheet.time.starts_at) + [sheet for sheet in sheets if not sheet.time]
