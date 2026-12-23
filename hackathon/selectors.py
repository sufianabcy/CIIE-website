"""Looking things up at an event with teams: whose rooms and classrooms, what a judge has to mark and which teams a mentor has."""

from collections import defaultdict
from dataclasses import dataclass

from django.db.models import Count, Q
from django.utils import timezone

from access.models import EventJob
from access.parts import RUN_EVENT
from access.rules import Rights
from access.selectors import events_where
from events.models import Event

from . import rubric
from .models import Assignment, AttendanceSession, Round, Team, team_number_order


# --- Rooms and attendance ---------------------------------------------------------------------------


def volunteer_rooms(rights) -> list[int] | None:
    """None for organisers (every room), or the ids of the rooms this volunteer looks after (maybe none)."""
    if rights.can(RUN_EVENT):
        return None
    volunteer = rights.jobs.get(EventJob.Job.VOLUNTEER)
    return list(volunteer.rooms.values_list("pk", flat=True)) if volunteer else []


def _attendance_rooms(user, event) -> list[int] | None:
    """The rooms whose attendance this person may take, or None for any.

    That is any for admins and for organisers with the attendance switch. A volunteer who has rooms takes it only in those;
    one with no rooms yet, in any classroom whose link they are given (each link shows only its own classroom).
    """
    rights = Rights(user, event)
    if rights.can_everywhere("take_attendance"):
        return None
    if not rights.can("take_attendance"):
        return []
    return volunteer_rooms(rights) or None


def can_take(user, session) -> bool:
    rooms = _attendance_rooms(user, session.event)
    return rooms is None or session.room_id in rooms


def open_sessions(user, event) -> list[AttendanceSession]:
    """The attendance links that work now, for the classrooms where this person may take it."""
    now, rooms = timezone.now(), _attendance_rooms(user, event)
    sessions = event.attendance_sessions.filter(opens_at__lte=now, expires_at__gt=now).select_related("room")
    return list(sessions if rooms is None else sessions.filter(room__in=rooms))


# --- Judging ----------------------------------------------------------------------------------------


@dataclass
class JudgedRound:
    """One round, with the teams that one judge marks in it."""

    round: Round
    assignments: list[Assignment]

    @property
    def rooms(self) -> list[str]:
        return sorted({a.team.room.name for a in self.assignments if a.team.room})

    @property
    def done(self) -> int:
        return sum(1 for a in self.assignments if a.submitted_at)

    @property
    def finished(self) -> bool:
        return self.done == len(self.assignments)


def rounds_to_judge(job: EventJob, *also) -> list[JudgedRound]:
    """The rounds in which this judge has teams that are still in the running. also: what else to fetch with each team."""
    mine = defaultdict(list)
    for assignment in job.assignments.select_related("team__room", "team__mentor").prefetch_related(*also).order_by("team__name"):
        mine[assignment.round_id].append(assignment)
    out = []
    for round_ in job.event.rounds.prefetch_related("criteria"):
        ids = rubric.eligible_team_ids(round_)
        teams = [a for a in mine[round_.pk] if ids is None or a.team_id in ids]
        if teams:
            out.append(JudgedRound(round_, teams))
    return out


def rounds_with_counts(event) -> list[Round]:
    """The rounds of an event with their criteria, how many mark sheets the judges have (round.sheets) and how many of those
    are in (round.handed_in)."""
    return list(event.rounds.prefetch_related("criteria").annotate(
        sheets=Count("assignments"), handed_in=Count("assignments", filter=Q(assignments__submitted_at__isnull=False))))


def events_to_copy_from(event, person):
    """The other events with judges, whose rounds and mark sheets can be used again at this one. Someone else's draft is not
    among them."""
    known = ~Q(status=Event.Status.DRAFT) | Q(pk__in=events_where(person))
    return Event.objects.with_block("judges").filter(known).exclude(pk=event.pk).order_by("-starts_at")


def judged_teams(event) -> dict[int, list[Team]]:
    """{person: the teams they mark, in any round}, for the judges of this event."""
    teams = defaultdict(set)
    for assignment in Assignment.objects.filter(round__event=event).select_related("faculty", "team"):
        teams[assignment.faculty.person_id].add(assignment.team)
    return {person: sorted(theirs, key=team_number_order) for person, theirs in teams.items()}


# --- Mentors ----------------------------------------------------------------------------------------


def mentored_teams(event) -> dict[int, list[Team]]:
    """{person: the teams they mentor}, for the mentors of this event who have an account."""
    teams = defaultdict(list)
    for team in sorted(event.teams.exclude(mentor=None), key=team_number_order):
        teams[team.mentor_id].append(team)
    return dict(teams)


def teams_to_mentor(job: EventJob, *also) -> list[Team]:
    """The teams of this mentor. also: what else to fetch with each team."""
    teams = job.event.teams.filter(mentor=job.person_id).select_related("room").prefetch_related(*also)
    return sorted(teams, key=team_number_order)
