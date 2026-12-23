"""Choosing the winners of an event, and showing them on its page once someone else has looked at them too."""

from django.db import transaction
from django.utils import timezone

from .models import Result

Status = Result.Status


class SameEyes(Exception):
    """Whoever chose the winners can't be the one who looks at them once more."""


@transaction.atomic
def choose(event, prizes, by) -> bool:
    """Make these the winners: [(the name of a prize, the registrations of who gets it)], the first prize first. When that
    changes anything, someone else has to look at all of them before they are on the event's page (again)."""
    chosen = {(name, one.pk): rank for rank, (name, registrations) in enumerate(prizes, start=1) for one in registrations}
    now = {(result.position, result.registration_id): result for result in event.results.all()}
    if chosen == {key: result.rank for key, result in now.items()}:
        return False
    for key, result in now.items():
        if key not in chosen:
            result.delete()
    for (name, registration), rank in chosen.items():
        Result.objects.update_or_create(event=event, registration_id=registration, position=name, defaults={
            "rank": rank, "status": Status.DRAFT, "drafted_by": by, "checked_by": None, "checked_at": None, "published_at": None})
    return True


@transaction.atomic
def show(event, by) -> None:
    """Put the winners on the event's page. That is the second look at them, so it is never for the one who chose them."""
    waiting, now = event.results.filter(status=Status.DRAFT), timezone.now()
    if waiting.filter(drafted_by=by).exists():
        raise SameEyes
    waiting.update(status=Status.PUBLISHED, checked_by=by, checked_at=now, published_at=now)
    event.results.filter(status=Status.CHECKED).update(status=Status.PUBLISHED, published_at=now)


def hide(event) -> None:
    """Take the winners off the event's page. Before they are on it again, someone looks at them once more."""
    event.results.update(status=Status.DRAFT, checked_by=None, checked_at=None, published_at=None)
