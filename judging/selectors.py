"""Looking things up about the judging: what a judge has to mark, how the teams did, and what the people of a team see."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Count, Q, prefetch_related_objects
from django.utils.text import get_text_list

from access.models import EventJob
from access.selectors import events_where
from events.models import Event
from teams.models import Team, team_number_order

from . import rubric
from .models import Assignment, Round, RoundOutcome


# --- Rounds, and who marks in them ------------------------------------------------------------------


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
    """The rounds in which this judge has teams that are still in the running, and those teams by number and name. also: what
    else to fetch with each team."""
    mine = defaultdict(list)
    for assignment in job.assignments.select_related("team__room", "team__mentor").prefetch_related(*also):
        mine[assignment.round_id].append(assignment)
    out = []
    for round_ in job.event.rounds.prefetch_related("criteria"):
        ids = rubric.eligible_team_ids(round_)
        teams = [a for a in mine[round_.pk] if ids is None or a.team_id in ids]
        if teams:
            out.append(JudgedRound(round_, sorted(teams, key=lambda a: team_number_order(a.team))))
    return out


def round_to_mark(rounds: list[JudgedRound]) -> JudgedRound | None:
    """The round that a judge looks at now: an open one with teams left to mark, or another open one; else the next one to
    open; else the last."""
    opened = [judged for judged in rounds if judged.round.state == "open"]
    ahead = [judged for judged in rounds if judged.round.state in ("upcoming", "not scheduled")]
    return ([judged for judged in opened if not judged.finished] or opened or ahead or rounds[-1:] or [None])[0]


def chosen_round(rounds, asked=None) -> Round | None:
    """The round that a page shows: the one with this number, as the address says it, or else the one that is on or comes next."""
    ahead = [round_ for round_ in rounds if round_.state != "closed"]
    return next((round_ for round_ in rounds if str(round_.pk) == asked), None) or (ahead or rounds[-1:] or [None])[0]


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


@dataclass
class Place:
    """How one team did at the event as a whole."""

    team: Team
    scores: dict[int, dict]  # {round id: rubric.average_of}, for the rounds in which it has marks
    percents: dict[int, Decimal]  # {round id: the same, out of 100}
    total: Decimal | None = None  # all rounds together, out of 100: only where they count, and once it has marks in each of them
    place: int = 0  # as in Standing


def ranking(event) -> list[Place]:
    """The teams of an event, the best first. Usually the last round decides: a team that has marks in it is before one that
    only got to an earlier round. Where all rounds count, the teams with marks in the most rounds come first, and among them
    the one with the best marks in all of these together."""
    rounds = list(event.rounds.prefetch_related("criteria"))
    all_count, shares = rubric.settings_for(event).all_rounds_count, rubric.shares(rounds)
    sheets = defaultdict(list)
    for round_ in rounds:
        for sheet in rubric.sheets_of(round_).filter(submitted_at__isnull=False).prefetch_related("scores"):
            sheets[round_.pk, sheet.team_id].append(sheet)
    ranked = []
    for team in event.teams.all():
        in_these = [round_ for round_ in rounds if (round_.pk, team.pk) in sheets]
        scores = {round_.pk: rubric.average_of(round_, sheets[round_.pk, team.pk]) for round_ in in_these}
        row = Place(team, scores, {round_.pk: rubric.percent(round_, scores[round_.pk]["total"]) for round_ in in_these})
        together = sum((row.percents[pk] * shares[pk] for pk in scores), Decimal(0)).quantize(Decimal("0.01"))
        if all_count and in_these and len(in_these) == len(rounds):
            row.total = together
        if all_count:
            marks = (len(in_these), together)
        else:
            marks = (in_these[-1].position, scores[in_these[-1].pk]["total"]) if in_these else (-1, Decimal(0))
        ranked.append((marks, row))
    ranked.sort(key=lambda one: (-one[0][0], -one[0][1], team_number_order(one[1].team)))
    in_order = [marks for marks, _ in ranked]
    for marks, row in ranked:
        row.place = in_order.index(marks) + 1 if row.scores else 0
    return [row for _, row in ranked]


def first_places(event, many: int) -> dict[int, list[Team]]:
    """{1: the best team, 2: ...}, up to this place. Teams with the same marks are on one place together, and the places after
    it that they would have filled are not there."""
    places = defaultdict(list)
    for row in ranking(event):
        if 0 < row.place <= many:
            places[row.place].append(row.team)
    return dict(places)


def deciding_rounds(event) -> list[Round]:
    """The rounds that say who is best: the last one that has marks, or all of them where all rounds count. None before there
    are any marks."""
    rounds = list(event.rounds.annotate(handed_in=Count("assignments__submitted_at"))) if event.has("judges") else []
    marked = [round_ for round_ in rounds if round_.handed_in]
    return rounds if marked and rubric.settings_for(event).all_rounds_count else marked[-1:]


def missing_sheets(rounds) -> int:
    """How many mark sheets of these rounds are not in yet."""
    return sum(rubric.sheets_of(round_).filter(submitted_at__isnull=True).count() for round_ in rounds)


def judged_teams(event) -> dict[int, list[Team]]:
    """{person: the teams they mark, in any round}, for the judges of this event."""
    teams = defaultdict(set)
    for assignment in Assignment.objects.filter(round__event=event).select_related("faculty", "team"):
        teams[assignment.faculty.person_id].add(assignment.team)
    return {person: sorted(theirs, key=team_number_order) for person, theirs in teams.items()}


@dataclass
class Group:
    """Teams and the judges who mark them, and no other team."""

    teams: list[Team] = field(default_factory=list)
    judges: list[EventJob] = field(default_factory=list)

    @property
    def size(self) -> int:
        return len(self.teams)

    def who(self) -> str:
        return get_text_list([str(judge) for judge in self.judges], "and") or f"{self.teams[0].name} (no faculty yet)"


def groups_in(round_) -> list[Group]:
    """All the teams of an event in groups, so that everyone who marks in this round does it in one of them only. A team that nobody
    marks is a group of its own."""
    group_of, teams_of = {team.pk: Group([team]) for team in round_.event.teams.select_related("room").order_by("name")}, defaultdict(set)
    for sheet in round_.assignments.select_related("faculty__person").order_by("faculty__person__full_name"):
        teams_of[sheet.faculty].add(sheet.team_id)
    for judge, theirs in teams_of.items():
        whole = Group()
        for part in {id(group_of[team]): group_of[team] for team in theirs}.values():
            whole.teams += part.teams
            whole.judges += part.judges
        whole.judges.append(judge)
        group_of.update({team.pk: whole for team in whole.teams})
    groups = list({id(group): group for group in group_of.values()}.values())
    for group in groups:
        group.teams.sort(key=lambda team: team.name)
        group.judges.sort(key=str)
    return groups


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


def rounds_for_students(event, team, times=None) -> list[dict]:
    """The rounds as the people of this team see them, or as someone without a team does: when each one is, whether the judges
    have marked the team, whether it goes on, and its marks once they are shown. times: when the team is on, by round."""
    rounds = []
    for round_ in event.rounds.prefetch_related("criteria"):
        still_in = rubric.eligible_team_ids(round_)
        if team and still_in is not None and team.pk not in still_in and not event.is_hackathon:
            break  # their team didn't go on to this round
        sheets = list(Assignment.objects.filter(round=round_, team=team).select_related("faculty__person")
                      .order_by("faculty__person__full_name")) if team else []
        released = round_.marks_released()
        rounds.append({
            "round": round_, "released": released, "next": rubric.next_round(round_), "time": (times or {}).get(round_),
            "jury": [sheet.faculty.person.display_name for sheet in sheets] if SHOW_JURY_TO_STUDENTS and event.show_jury_to_students else [],
            "marks": _marks_of(team, round_) if team and released else None,
            # Before the marks are shown: only whether they are in, never a number.
            "status": ("submitted" if all(sheet.submitted_at for sheet in sheets) else "pending") if sheets else None,
            "outcome": RoundOutcome.objects.filter(round=round_, team=team).first() if team and rubric.eliminating(event) else None,
        })
    return rounds
