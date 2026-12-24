"""Looking things up about who came: the lists of an event, who is on each, and whose classrooms someone may take."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Count, F, Prefetch, Q
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from access.rules import Rights
from access.selectors import volunteer_rooms
from judging.rubric import eligible_team_ids
from registrations.models import Registration
from teams.models import Team, team_number_order

from .models import AttendanceList, Presence

SOON = timedelta(minutes=30)
MOST_DAYS = 14  # an event over more days than that doesn't get a list for each


# --- The lists of a whole event ---------------------------------------------------------------------


def lists_of(event) -> list[AttendanceList]:
    """The lists of the whole event in the order they are used. There is none until somebody opens the page to tick names."""
    lists = event.attendance_lists.filter(room=None).select_related("round")
    return sorted(lists, key=lambda one: (one.starts_at is None, one.starts_at or one.created_at, one.pk))


def list_now(lists) -> AttendanceList | None:
    """The one of these to tick on now: of today's lists the last that has started or is about to, or else today's first. On
    a day without a list, the last one before it."""
    today, soon = timezone.localdate(), timezone.now() + SOON
    todays = [one for one in lists if one.starts_at and timezone.localdate(one.starts_at) == today]
    started = [one for one in lists if one.starts_at and one.starts_at <= soon]
    if todays and todays[0] not in started:
        return todays[0]
    if started:
        return started[-1]
    return lists[0] if lists else None


def day_of(event, moment) -> int:
    """Which day of the event this is: 1 is the first."""
    return (timezone.localdate(moment) - timezone.localdate(event.starts_at)).days + 1


def days_without_a_list(event, lists) -> list[int]:
    """The days of an event that goes on for more than one."""
    days, has_one = day_of(event, event.ends_at), {one.day for one in lists}
    return [day for day in range(1, days + 1) if day not in has_one] if 1 < days <= MOST_DAYS else []


def rounds_without_a_list(event, lists) -> list:
    """The rounds of an event that has more than one."""
    rounds, has_one = list(event.rounds.order_by("position")), {one.round_id for one in lists}
    return [round_ for round_ in rounds if round_.pk not in has_one] if len(rounds) > 1 else []


def where_to_tick(event) -> str:
    """The page for whoever comes in: the scanner where people have a pass, else the names."""
    return reverse("door" if event.has("pass") else "who_came", args=[event.slug])


# --- Who is on a list -------------------------------------------------------------------------------


@dataclass
class Group:
    """The people of one team, or everyone who is in none. Each of them has .presence, what was noted about them on this list
    (or None), and .is_here."""

    team: Team | None
    people: list[Registration]

    @property
    def here(self) -> int:
        return sum(person.is_here for person in self.people)

    @property
    def total(self) -> int:
        return len(self.people)

    @property
    def complete(self) -> bool:
        return self.here == self.total


def in_room_now(on):
    """The people whose teams are in the classroom of this list now."""
    return on.event.registrations.with_a_place().filter(team_membership__team__room=on.room_id)


def _is_done(on, noted) -> bool:
    """Whether nobody joins a classroom's list any more: it is final, and somebody took it with its link. noted: how those on
    it were noted."""
    return on.is_final() and Presence.How.LINK in noted


def people_on(on):
    """Who is on a list: whoever has a place at the event, or only the teams of its round or its classroom. Someone who was
    noted on it stays there, also when their team moves on."""
    everyone = on.event.registrations
    if on.room_id:
        noted = Q(pk__in=on.presences.values("registration"))
        is_done = _is_done(on, on.presences.order_by().values_list("how", flat=True).distinct())
        return everyone.filter(noted if is_done else noted | Q(pk__in=in_room_now(on).values("pk")))
    going_on = eligible_team_ids(on.round) if on.round_id else None
    if going_on is None:
        return everyone.with_a_place()
    return everyone.with_a_place().filter(Q(team_membership__team__in=going_on) | Q(pk__in=_here(on)))


def _here(on):
    return on.presences.filter(is_here=True).values("registration")


def how_many(on) -> dict[str, int]:
    """How many of the people on a list are here, and how many are on it."""
    people = people_on(on)
    return {"here": people.filter(pk__in=_here(on)).count(), "total": people.count()}


def as_it_stands(event) -> tuple[str, int, int]:
    """How the list for now stands: its name, or "" while there is only one; how many people are here; how many are on it."""
    lists = lists_of(event)
    if on := list_now(lists):
        return on.label if len(lists) > 1 else "", *how_many(on).values()
    return "", 0, event.registrations.with_a_place().count()


def with_presence(on, registrations) -> list[Registration]:
    """These people by name, each with .presence and .is_here."""
    noted = Prefetch("presences", on.presences.select_related("by", "team"), to_attr="noted")
    people = list(registrations.select_related("person", "team_membership__team").prefetch_related(noted)
                  .order_by(Lower("person__full_name"), "pk"))
    for person in people:
        person.presence = person.noted[0] if person.noted else None
        person.is_here = bool(person.presence and person.presence.is_here)
    return people


def _team_on(on, person) -> Team | None:
    """The team under which someone is on a list. A classroom's list keeps the one they were in when they were noted."""
    if not on.event.has("teams"):
        return None
    if on.room_id and person.presence and person.presence.team:
        return person.presence.team
    return person.team


def groups_on(on) -> list[Group]:
    """Everyone on a list by name, and team by team where the event has teams. Where anyone can just come, whoever came last is
    on top."""
    teams, groups, people = {}, defaultdict(list), with_presence(on, people_on(on))
    if on.event.is_walk_in:
        people.sort(key=lambda person: person.presence.at.timestamp() if person.is_here else 0, reverse=True)
    for person in people:
        team = _team_on(on, person)
        teams[team and team.pk] = team
        groups[team and team.pk].append(person)
    in_order = sorted(groups, key=lambda pk: (pk is None, team_number_order(teams[pk]) if pk else ()))
    return [Group(teams[pk], groups[pk]) for pk in in_order]


def group_of(on, registration) -> Group:
    """This person's team with everyone in it. Someone without a team is on their own."""
    [person] = with_presence(on, on.event.registrations.filter(pk=registration.pk))
    team = _team_on(on, person)
    return team_group(on, team) if team else Group(None, [person])


def team_group(on, team) -> Group:
    return Group(team, with_presence(on, on.event.registrations.with_a_place().filter(team_membership__team=team)))


def who_is_here(event, teams) -> dict[int, set[int]]:
    """{team: the registrations of those in it who are here}, for these teams on a day of the event. It goes by the list to tick
    on now or, with rooms, by the last list of today on which somebody of the team was noted. A team isn't in it while nobody
    can tell."""
    if not 1 <= day_of(event, timezone.now()) <= day_of(event, event.ends_at):
        return {}
    if event.has("rooms"):
        return _here_in_their_rooms(event, teams)
    on = list_now(lists_of(event))
    if on is None or not on.presences.filter(is_here=True).exists():
        return {}
    here = {team.pk: set() for team in teams}
    of_theirs = on.presences.filter(is_here=True, registration__team_membership__team__in=teams)
    for team, person in of_theirs.values_list("registration__team_membership__team", "registration"):
        here[team].add(person)
    return here


def _here_in_their_rooms(event, teams) -> dict[int, set[int]]:
    here, taken = {}, {}
    noted = Presence.objects.filter(list__event=event, list__room__isnull=False, list__opens_at__date=timezone.localdate(), team__in=teams)
    for team, on, person, is_here in noted.order_by("list__opens_at", "list").values_list("team", "list", "registration", "is_here"):
        if taken.get(team) != on:
            taken[team], here[team] = on, set()
        if is_here:
            here[team].add(person)
    return here


def noted_about(registration) -> list[Presence]:
    """What the lists say about one person, the oldest first: where they were here, and in which classroom they were missing."""
    noted = registration.presences.select_related("list__round").order_by("at")
    return [presence for presence in noted if presence.is_here or presence.list.room_id]


# --- Classrooms -------------------------------------------------------------------------------------


def classroom_lists(event):
    """The lists of the classrooms, the newest first. Each has a link that works for a time."""
    return event.attendance_lists.exclude(room=None).select_related("room").order_by("-opens_at", "room__name")


@dataclass
class Classroom:
    """The list of a classroom with everyone on it: {registration: what was noted about them, or None}."""

    list: AttendanceList
    people: dict[int, Presence | None]

    def how_many(self, is_here: bool) -> int:
        return sum(presence is not None and presence.is_here == is_here for presence in self.people.values())

    @property
    def here(self) -> int:
        return self.how_many(True)

    @property
    def total(self) -> int:
        return len(self.people)

    @property
    def is_taken(self) -> bool:
        return any(self.people.values())


def classrooms(event) -> list[Classroom]:
    """How the lists of all classrooms stand, the newest first. It takes three looks at the database, however many there are."""
    lists, in_room, noted = list(classroom_lists(event)), defaultdict(list), defaultdict(dict)
    for room, person in event.registrations.with_a_place().values_list("team_membership__team__room", "pk"):
        in_room[room].append(person)
    for presence in Presence.objects.filter(list__in=lists).select_related("by", "team"):
        noted[presence.list_id][presence.registration_id] = presence
    for on in lists:
        if not _is_done(on, {presence.how for presence in noted[on.pk].values()}):
            noted[on.pk] = {**dict.fromkeys(in_room[on.room_id]), **noted[on.pk]}
    return [Classroom(on, noted[on.pk]) for on in lists]


def _rooms_they_take(person, event) -> list[int] | None:
    """The rooms whose attendance this person may take, or None for any.

    That is any for admins and for organisers with the attendance switch. A volunteer who has rooms takes it only in those;
    one with no rooms yet, in any classroom whose link they are given (each link shows only its own classroom).
    """
    rights = Rights(person, event)
    if rights.can_everywhere("take_attendance"):
        return None
    if not rights.can("take_attendance"):
        return []
    return volunteer_rooms(rights) or None


def may_take(person, on) -> bool:
    rooms = _rooms_they_take(person, on.event)
    return rooms is None or on.room_id in rooms


def open_links(person, event) -> list[AttendanceList]:
    """The lists of the classrooms where this person may take attendance now."""
    now, rooms = timezone.now(), _rooms_they_take(person, event)
    links = classroom_lists(event).filter(opens_at__lte=now, closes_at__gt=now)
    return list(links if rooms is None else links.filter(room__in=rooms))


def last_taken(event) -> dict[int, dict]:
    """{team: {"name", "here", "total"}} of the last classroom's list on which somebody of the team was noted."""
    noted = Presence.objects.filter(list__event=event, list__room__isnull=False, team__isnull=False).order_by("list__opens_at")
    rows = noted.values("team", "list").annotate(name=F("list__name"), here=Count("pk", filter=Q(is_here=True)), total=Count("pk"))
    return {row["team"]: row for row in rows}  # of two for the same team the later one stays


# --- For the report and the files -------------------------------------------------------------------


def here_on_each(event) -> dict[int, int]:
    """{list: how many people were here on it}, of those who have a place at the event."""
    here = Presence.objects.filter(is_here=True, registration__in=event.registrations.with_a_place())
    return dict(here.order_by().values_list("list").annotate(n=Count("pk")))


def came_when(event) -> list[tuple[str, int]]:
    """How many people were here each time attendance was taken, for an event where that was more than once: [("Day 1", 36),
    ("Day 2", 30)]. The classrooms' lists of one day that have the same name are one time."""
    lists = lists_of(event) or list(classroom_lists(event).order_by("opens_at", "room__name"))
    time_of = {on.pk: (on.label, timezone.localdate(on.opens_at) if on.room_id else None) for on in lists}
    here = Presence.objects.filter(list__in=lists, is_here=True, registration__in=event.registrations.with_a_place())
    came = {time: set() for time in time_of.values()}
    for on, person in here.values_list("list", "registration"):
        came[time_of[on]].add(person)
    if len(came) < 2:
        return []
    days = {day for _, day in came}
    return [(f"{name}, {date_format(day, 'j M')}" if len(days) > 1 else name, len(people)) for (name, day), people in came.items()]


def first_presences(event) -> list[Presence]:
    """For everyone who came, where and how they were noted first."""
    here = Presence.objects.filter(is_here=True, registration__in=event.registrations.with_a_place())
    return list(here.select_related("list", "registration__person").order_by("registration_id", "at", "pk").distinct("registration_id"))
