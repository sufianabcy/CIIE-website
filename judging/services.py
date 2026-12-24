"""Opening and closing a round, showing the teams their marks, and the marks themselves: given by a judge, changed or opened
again by someone who may, with the reason on record."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import STAR_SCALE, Assignment, MarkChange, Score


# --- Rounds and marks ---------------------------------------------------------


def open_round_now(round_):
    now = timezone.now()
    round_.opens_at = now
    if round_.closes_at and round_.closes_at <= now:
        round_.closes_at = None
    round_.save(update_fields=["opens_at", "closes_at"])


def close_round_now(round_):
    now = timezone.now()
    if not round_.opens_at or round_.opens_at >= now:
        round_.opens_at = now - timezone.timedelta(seconds=1)
    round_.closes_at = now
    round_.save(update_fields=["opens_at", "closes_at"])


def show_marks(round_):
    """Every team sees its own marks of this round from now on."""
    round_.results_published_at = timezone.now()
    round_.save(update_fields=["results_published_at"])


def hide_marks(round_):
    """No team sees its marks any more, also when they came by themselves at a time chosen before."""
    round_.results_published_at = None
    if round_.marks_released():
        round_.release_marks_at = None
    round_.save(update_fields=["results_published_at", "release_marks_at"])


class MarkingClosed(Exception):
    pass


def _check_ratings(assignment, ratings: dict):
    """Every rating a whole number of stars from 1 to 5 for a criterion of this round, whatever page or tool sent it.
    Marks are never taken from the page: Score works them out from the stars and the criterion's maximum."""
    for criterion, value in ratings.items():
        if criterion.round_id != assignment.round_id:
            raise ValidationError("That criterion belongs to another round.")
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= STAR_SCALE:
            raise ValidationError(f"{criterion.label}: choose from 1 to {STAR_SCALE} stars.")


def _put_ratings(assignment, ratings: dict) -> bool:
    """Store the stars given, and say whether any of them are new. A criterion left without stars keeps what it had (nothing,
    or marks typed in before star ratings): an unrated criterion never counts as zero."""
    given, is_new = {score.criterion_id: score for score in assignment.scores.all()}, False
    for criterion, value in ratings.items():
        score = given.get(criterion.pk) or Score(assignment=assignment)
        if value is None or score.rating == value:
            continue
        score.criterion, score.rating = criterion, value
        score.save()
        is_new = True
    return is_new


def unrated(assignment) -> list:
    """The round's criteria this marksheet has nothing for yet."""
    given = set(assignment.scores.values_list("criterion_id", flat=True))
    return [c for c in assignment.round.criteria.all() if c.pk not in given]


@transaction.atomic
def save_ratings(assignment, ratings: dict, remarks: str, submit: bool, extras: dict | None = None):
    """Faculty saving their own marksheet. ratings: {criterion: 1-5 stars or None}. extras: comments, red flags,
    self-score, recommendation and "advance anyway" from the marksheet. Submitting needs every criterion rated. The page sends
    the whole sheet along after every star, so only what is new is stored."""
    assignment = Assignment.objects.select_for_update().select_related("round").get(pk=assignment.pk)
    if assignment.is_submitted:
        raise MarkingClosed("These marks are already submitted. Ask an admin if something needs changing.")
    if not assignment.round.is_open():
        raise MarkingClosed(f"Marking for {assignment.round} is closed.")
    _check_ratings(assignment, ratings)
    is_new = _put_ratings(assignment, ratings)
    if submit:
        missing = unrated(assignment)
        if missing:
            raise ValidationError("Rate every criterion before submitting: " + ", ".join(c.label for c in missing) + ".")
        assignment.submitted_at = timezone.now()
    for key, value in {"remarks": remarks, **(extras or {})}.items():
        if value != getattr(assignment, key) and (value is not None or key == "self_score"):
            setattr(assignment, key, value)
            is_new = True
    if is_new or submit:
        assignment.save()
    return assignment


# --- Changing marks after the fact (admins, or organisers with the switch) -----------


def _marks_by_label(assignment):
    return {s.criterion.label: float(s.marks) for s in assignment.scores.select_related("criterion")}


@transaction.atomic
def change_marks(assignment, by, ratings: dict, reason: str, remarks=None):
    """Re-rate one allocation, recording who, when, why, and the marks before and after.
    ratings: {criterion: 1-5 stars or None}; None leaves that criterion as it was."""
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Give a reason for changing these marks.")
    assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
    before = _marks_by_label(assignment)
    _check_ratings(assignment, ratings)
    _put_ratings(assignment, ratings)
    if remarks is not None:
        assignment.remarks = remarks
        assignment.save(update_fields=["remarks", "updated_at"])
    return MarkChange.objects.create(
        assignment=assignment, changed_by=by, reason=reason, before=before, after=_marks_by_label(assignment)
    )


@transaction.atomic
def reopen_marks(assignment, by, reason: str):
    """Let the faculty member edit a submitted marksheet again (while the round is open)."""
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Give a reason for reopening.")
    assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
    if not assignment.submitted_at:
        raise ValidationError("These marks aren't submitted, so there's nothing to reopen.")
    assignment.submitted_at = None
    assignment.save(update_fields=["submitted_at", "updated_at"])
    marks = _marks_by_label(assignment)
    return MarkChange.objects.create(
        assignment=assignment, kind=MarkChange.Kind.REOPENED, changed_by=by, reason=reason, before=marks, after=marks
    )
