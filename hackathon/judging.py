"""Which judge marks which team, at an event where the teams have no rooms. Where they have rooms, a judge gets the teams of
one room (services.py and rooms.py)."""

import random
from collections import Counter, defaultdict

from django.db import transaction

from .models import Assignment
from .rubric import eligible_teams


def closed_to(judge) -> dict[int, str]:
    """{team: why} for the teams that this judge never marks."""
    teams, person = judge.event.teams, judge.person_id
    return {
        **dict.fromkeys(teams.filter(members__registration__person=person).values_list("pk", flat=True), "They are in this team"),
        **dict.fromkeys(teams.filter(mentor=person).values_list("pk", flat=True), "They guide this team"),
    }


def without_a_judge(round_):
    """The teams that go through this round and that nobody marks in it."""
    judged = Assignment.objects.filter(round=round_, faculty__is_active=True)
    return eligible_teams(round_).exclude(pk__in=judged.values("team"))


@transaction.atomic
def share_out(event, rounds, per_team: int) -> tuple[int, list]:
    """Give the teams judges until each has this many in each of these rounds: (how many were given, the teams that still have
    fewer, because nobody else may mark them).

    The judges a team has already stay. Of the others the ones with the fewest teams come first, so that all of them get
    about as many; in a later round, those who know the team from the first one.
    """
    judges = list(event.jobs.judges().active())
    closed = {judge.pk: closed_to(judge) for judge in judges}
    known, given, short = defaultdict(set), 0, set()
    for round_ in rounds:
        has, busy = defaultdict(set), Counter()
        for team, judge in Assignment.objects.filter(round=round_, faculty__in=judges).values_list("team", "faculty"):
            has[team].add(judge)
            busy[judge] += 1
        teams = list(eligible_teams(round_))
        random.shuffle(teams)
        for team in teams:
            free = [judge for judge in judges if judge.pk not in has[team.pk] and team.pk not in closed[judge.pk]]
            free.sort(key=lambda judge: (judge.pk not in known[team.pk], busy[judge.pk], random.random()))
            for judge in free[:max(per_team - len(has[team.pk]), 0)]:
                Assignment.objects.create(round=round_, faculty=judge, team=team, source=Assignment.Source.RANDOM)
                has[team.pk].add(judge.pk)
                busy[judge.pk] += 1
                given += 1
            if len(has[team.pk]) < per_team:
                short.add(team)
            known[team.pk] = known[team.pk] or set(has[team.pk])
    return given, sorted(short, key=lambda team: team.name.lower())


@transaction.atomic
def set_teams(judge, round_, teams) -> list:
    """Make these the teams that a judge marks in a round, less the ones they never mark. Returns the teams that stay
    although they aren't among these, because the judge has given them marks."""
    chosen = {team.pk for team in teams} - set(closed_to(judge))
    now = {assignment.team_id: assignment for assignment in Assignment.objects.filter(round=round_, faculty=judge).select_related("team")}
    stay = []
    for team, assignment in now.items():
        if team in chosen:
            continue
        if assignment.scores.exists():
            stay.append(assignment.team)
        else:
            assignment.delete()
    for team in eligible_teams(round_).filter(pk__in=chosen - set(now)):
        Assignment.objects.create(round=round_, faculty=judge, team=team, source=Assignment.Source.WEBSITE)
    return stay
