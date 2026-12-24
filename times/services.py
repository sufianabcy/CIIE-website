"""Giving teams their times, and moving them. Only this file writes them. Nobody gets an email about it: a team sees its time on
its own page, and a judge sees the teams in this order."""

import random
from collections import Counter
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F

from events.models import Event

from .models import TeamTime
from .planning import plan
from .selectors import judges_in, teams_to_plan, times_in, without_a_time


class TimesError(Exception):
    """A change to the times that can't be made, with the reason to show."""


def _one_at_a_time(event) -> None:
    """Whoever changes the times of this event at the same moment waits until this is done."""
    Event.objects.select_for_update(no_key=True).get(pk=event.pk)


def _give(event, round_, teams, **how) -> list[TeamTime]:
    planned = plan(teams, judges_in(round_), **how)
    return TeamTime.objects.bulk_create(
        [TeamTime(team=team, round=round_, starts_at=turn, minutes=how["minutes"], place=place) for team, turn, place in planned])


@transaction.atomic
def give_times(event, round_, *, start, minutes, places=(), pause=None, mixed=False) -> list[TeamTime]:
    """Give every team in this round a time, in place of the times they had. places, pause: see planning.plan. mixed: in any order,
    and not by the teams' numbers and names."""
    _one_at_a_time(event)
    teams = teams_to_plan(event, round_)
    if not teams:
        raise TimesError("There is no team with people in it yet.")
    if mixed:
        random.shuffle(teams)
    TeamTime.objects.filter(team__event=event, round=round_).delete()
    return _give(event, round_, teams, start=start, minutes=minutes, places=places, pause=pause)


@transaction.atomic
def give_the_rest(event, round_) -> list[TeamTime]:
    """The teams without a time come after the last one, in the same places and for as long as most of the others."""
    _one_at_a_time(event)
    times = list(times_in(event, round_))
    if not times:
        raise TimesError("Give the teams their times first.")
    return _give(event, round_, without_a_time(event, round_), start=max(time.ends_at for time in times),
                 minutes=Counter(time.minutes for time in times).most_common(1)[0][0],
                 places=list(dict.fromkeys(time.place for time in times if time.place)))


@transaction.atomic
def move_from(first, minutes, *, everywhere=True) -> int:
    """This team and all that come after it are on so many minutes later, or earlier when it is less than 0: everywhere, or only
    in the place of this one. Returns how many moved."""
    event = first.team.event
    _one_at_a_time(event)
    moved = [time.pk for time in times_in(event, first.round)
             if time.starts_at >= first.starts_at and (everywhere or time.where == first.where)]
    return TeamTime.objects.filter(pk__in=moved).update(starts_at=F("starts_at") + timedelta(minutes=minutes))


@transaction.atomic
def swap(one, other) -> None:
    """Two teams of a round take each other's turn."""
    for name in ("starts_at", "minutes", "place"):
        mine, theirs = getattr(one, name), getattr(other, name)
        setattr(one, name, theirs)
        setattr(other, name, mine)
    one.save()
    other.save()


def save_time(time) -> TeamTime:
    """A time that an organiser changed by hand, or a team's first one."""
    try:
        with transaction.atomic():
            time.save()
    except IntegrityError:
        raise TimesError("This team just got a time from someone else. Look at it first.") from None
    return time


@transaction.atomic
def rename_place(event, round_, old, new) -> int:
    """Everyone who would go to one place goes to another."""
    return TeamTime.objects.filter(team__event=event, round=round_, place=old).update(place=new)


@transaction.atomic
def take_away(event, round_) -> int:
    """No team has a time in this round any more."""
    return TeamTime.objects.filter(team__event=event, round=round_).delete()[0]
