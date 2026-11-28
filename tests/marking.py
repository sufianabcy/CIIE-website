"""Marks as they were stored before star ratings: typed in, with no stars. Old records must keep working."""

from decimal import Decimal

from django.utils import timezone

from hackathon.models import Score


def typed_marks(assignment, marks: dict, remarks="", submit=False, extras=None):
    """Store {criterion: marks or None} the way the old marks boxes did (no rating), plus remarks and extras."""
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
