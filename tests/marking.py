"""Short ways to make rounds, to give judges teams and to mark them; and marks as they were stored before star ratings."""

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from judging.allocation import give_teams
from judging.models import Assignment, Criterion, Round, Score
from judging.rubric import set_total
from judging.services import save_ratings
from teams.models import Team


def make_teams(event, *names) -> list[Team]:
    return [Team.objects.create(event=event, name=name) for name in names]


def make_round(event, name="Final", *lines, **details) -> Round:
    """An open round with a mark sheet: make_round(event, "Final", ("Idea", 10))."""
    now = timezone.now()
    times = {"opens_at": now - timedelta(hours=1), "closes_at": now + timedelta(hours=1)}
    round_ = Round.objects.create(event=event, name=name, position=event.rounds.count() + 1, **{**times, **details})
    for position, (label, marks) in enumerate(lines or [("Idea", 10)], start=1):
        Criterion.objects.create(round=round_, label=label, max_marks=marks, position=position)
    set_total(round_)
    return round_


def give(judge, round_, *teams) -> list[Assignment]:
    """Mark sheets as they are in the database, whoever may mark whom."""
    return [Assignment.objects.create(round=round_, faculty=judge, team=team) for team in teams]


def give_marks(assignment, stars=4, submit=True) -> None:
    save_ratings(assignment, dict.fromkeys(assignment.round.criteria.all(), stars), "", submit=submit)


def give_room(round_, judge, room):
    """This judge marks every team in this room: (how many are new, the ones they don't get)."""
    return give_teams(round_, [judge], list(room.teams.select_related("room")))


def typed_marks(assignment, marks: dict, remarks="", submit=False, extras=None):
    """Store {criterion: marks or None} the way the old marks boxes did (typed in, without stars), plus remarks and extras. Old
    records must keep working."""
    for criterion, value in marks.items():
        if value is None:
            Score.objects.filter(assignment=assignment, criterion=criterion).delete()
        else:
            Score.objects.update_or_create(assignment=assignment, criterion=criterion,
                                           defaults={"marks": Decimal(str(value)), "rating": None})
    assignment.remarks = remarks
    for key, value in (extras or {}).items():
        setattr(assignment, key, value)
    if submit:
        assignment.submitted_at = timezone.now()
    assignment.save()
    return assignment
