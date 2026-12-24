"""Working out when each team is on, so that nobody has to be with two teams at the same time."""

from collections import Counter
from datetime import datetime, timedelta


def plan(teams, judges, *, start: datetime, minutes: int, places, pause=None) -> list[tuple]:
    """[(a team, when it is on, its place)] for these teams, in this order as far as their judges allow.

    Time goes in turns of so many minutes. In each turn come the first teams that still wait and whose judges are free, one in
    each place. Without places the teams stay in their rooms and the judges go around: as many are on at once as judges can be
    with. judges: {team: whoever marks it}. pause: (from, until), when nobody is on.
    """
    waiting, turn, length, seen, planned = list(teams), start, timedelta(minutes=minutes), {}, []
    while waiting:
        if pause and turn < pause[1] and turn + length > pause[0]:
            turn = pause[1]
        on = _next_on(waiting, judges, places)
        free = list(places)
        # Judges stay where they were the last time, as far as they can.
        for team in sorted(on, key=lambda team: -sum(judge in seen for judge in judges.get(team.pk, ()))):
            place = _place_for(judges.get(team.pk, ()), free, seen) if places else ""
            if places:
                free.remove(place)
            seen.update(dict.fromkeys(judges.get(team.pk, ()), place))
            planned.append((team, turn, place))
        waiting = [team for team in waiting if team not in on]
        turn += length
    return planned


def _next_on(waiting, judges, places) -> list:
    on, busy = [], set()
    for team in waiting:
        # In their own rooms, the teams of a room come one after another as long as nobody marks them.
        needs = set(judges.get(team.pk, ())) or (set() if places else {f"room {team.room_id}"})
        if not needs & busy:
            on.append(team)
            busy |= needs
        if places and len(on) == len(places):
            break
    return on


def _place_for(judges, free, seen) -> str:
    there = Counter(seen[judge] for judge in judges if seen.get(judge) in free)
    return there.most_common(1)[0][0] if there else free[0]
