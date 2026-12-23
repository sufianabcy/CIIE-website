"""Looking things up at an event with teams: whose rooms and classrooms, what a judge has to mark and which teams a mentor has."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Count, Q, prefetch_related_objects
from django.utils import timezone

from access.models import EventJob
from access.parts import RUN_EVENT
from access.rules import Rights
from access.selectors import events_where
from events.models import Event

from . import rubric
from .models import Assignment, AttendanceSession, Round, RoundOutcome, Team, team_number_order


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
    """The rounds of an event with their criteria, how many mark sheets the judges have (round.sheets), how many of those are
    in (round.handed_in), and how many teams go on (round.going_on) of those it was decided for (round.decided)."""
    rounds = list(event.rounds.prefetch_related("criteria").annotate(
        decided=Count("outcomes"), going_on=Count("outcomes", filter=Q(outcomes__advanced=True))).order_by("position"))
    for round_ in rounds:
        counted = rubric.sheets_of(round_).aggregate(sheets=Count("pk"), handed_in=Count("submitted_at"))
        round_.sheets, round_.handed_in = counted["sheets"], counted["handed_in"]
    return rounds


def events_to_copy_from(event, person):
    """The other events with judges, whose rounds and mark sheets can be used again at this one. Someone else's draft is not
    among them."""
    known = ~Q(status=Event.Status.DRAFT) | Q(pk__in=events_where(person))
    return Event.objects.with_block("judges").filter(known).exclude(pk=event.pk).order_by("-starts_at")


@dataclass
class Standing:
    """How one team did in a round: the mark sheets of its judges, and what those that are in come to."""

    round: Round
    team: Team
    sheets: list[Assignment]
    score: dict | None  # rubric.team_score
    place: int = 0  # 1 is the best, and teams with the same marks share a place; 0 while no mark sheet is in

    @property
    def missing(self) -> list[str]:
        """The judges whose mark sheet isn't in yet."""
        return [sheet.faculty.person.display_name for sheet in self.sheets if not sheet.submitted_at]

    @property
    def lines(self) -> list[tuple]:
        """[(a line of the mark sheet, [what each judge gave for it, in the order of .sheets])]"""
        given = [{score.criterion_id: score.marks for score in sheet.scores.all()} for sheet in self.sheets]
        return [(line, [marks.get(line.pk) for marks in given]) for line in self.round.criteria.all()]


def standings(round_) -> list[Standing]:
    """The teams of a round, the best first, and at the end those without marks. Teams that didn't go on to it aren't there."""
    prefetch_related_objects([round_], "criteria")
    sheets = defaultdict(list)
    for sheet in rubric.sheets_of(round_).select_related("faculty__person").prefetch_related("scores").order_by("faculty__person__full_name"):
        sheets[sheet.team_id].append(sheet)
    rows = [Standing(round_, team, sheets[team.pk], rubric.average_of(round_, sheets[team.pk])) for team in rubric.eligible_teams(round_)]
    rows.sort(key=lambda row: (-row.score["total"] if row.score else 1, team_number_order(row.team)))
    marks = [row.score["total"] for row in rows if row.score]
    for row, total in zip(rows, marks):
        row.place = marks.index(total) + 1
    return rows


def best_teams(event, many: int) -> tuple[Round | None, list[Team]]:
    """The last round that has marks, and the teams with the best ones in it."""
    marked = event.rounds.filter(assignments__submitted_at__isnull=False) if event.has("judges") else event.rounds.none()
    round_ = marked.order_by("position").distinct().last()
    return round_, [row.team for row in standings(round_)[:many] if row.score] if round_ else []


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


# --- What the people of a team see ------------------------------------------------------------------

SHOW_JURY_TO_STUDENTS = False  # the judges are hidden from them, whatever the event's own switch says


def _marks_of(team, round_) -> dict | None:
    """A team's marks in one round: for each criterion, the average of the marks that are in. Only for a round whose marks are shown."""
    criteria = list(round_.criteria.all())
    submitted = list(Assignment.objects.filter(round=round_, team=team, submitted_at__isnull=False).prefetch_related("scores"))
    if not submitted:
        return None
    rows = []
    for c in criteria:
        given = [s.marks for a in submitted for s in a.scores.all() if s.criterion_id == c.pk]
        rows.append((c, (sum(given, Decimal("0")) / len(given)).quantize(Decimal("0.01")) if given else None))
    totals = [a.total() for a in submitted]
    return {"rows": rows, "total": (sum(totals, Decimal("0")) / len(totals)).quantize(Decimal("0.01")), "judges": len(submitted)}


def rounds_for_students(event, team) -> list[dict]:
    """The rounds as the people of this team see them, or as someone without a team does: when each one is, whether the judges
    have marked the team, whether it goes on, and its marks once they are shown."""
    rounds = []
    for round_ in event.rounds.prefetch_related("criteria"):
        still_in = rubric.eligible_team_ids(round_)
        if team and still_in is not None and team.pk not in still_in and not event.is_hackathon:
            break  # their team didn't go on to this round
        sheets = list(Assignment.objects.filter(round=round_, team=team).select_related("faculty__person")
                      .order_by("faculty__person__full_name")) if team else []
        released = round_.marks_released()
        rounds.append({
            "round": round_, "released": released, "next": rubric.next_round(round_),
            "jury": [sheet.faculty.person.display_name for sheet in sheets] if SHOW_JURY_TO_STUDENTS and event.show_jury_to_students else [],
            "marks": _marks_of(team, round_) if team and released else None,
            # Before the marks are shown: only whether they are in, never a number.
            "status": ("submitted" if all(sheet.submitted_at for sheet in sheets) else "pending") if sheets else None,
            "outcome": RoundOutcome.objects.filter(round=round_, team=team).first() if team and rubric.eliminating(event) else None,
        })
    return rounds
