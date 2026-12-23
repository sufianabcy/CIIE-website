"""Giving someone a job at an event, changing it and taking it away, and letting someone start events. Nothing else writes to
the tables of this module."""

from django.db import transaction

from people.services import make_faculty

from .models import EventJob, EventStarter
from .parts import PARTS

Job = EventJob.Job


def starting_parts(job: str, person) -> list[str]:
    """What is switched on for someone who has just been given this job. A student who organises doesn't see marks
    unless an admin switches it on for them."""
    hidden = {"see_marks"} if person.kind != person.Kind.FACULTY else set()
    return [name for name, part in PARTS.get(job, {}).items() if part.on and name not in hidden]


def _switched(job: str, parts, switches) -> list[str]:
    """These parts after switching some on or off: {"edit_teams": True}. A part that isn't named stays as it was."""
    return [name for name in PARTS.get(job, {}) if (switches or {}).get(name, name in parts)]


@transaction.atomic
def give_job(event, person, job: str, *, switches=None, extra=None, by=None) -> tuple[EventJob, bool]:
    """Give someone a job at this event: (the job, whether it is new). Nobody gets the same job twice there: someone who
    has it already keeps it, with these switches and columns changed.

    An organiser or a volunteer who was switched off is switched on again. A judge stays off: they were taken off the
    list on purpose while their marks stayed, and an uploaded list must not bring them back.
    """
    if job in EventJob.FOR_FACULTY:
        make_faculty(person)
    row, created = EventJob.objects.get_or_create(
        event=event, person=person, job=job,
        defaults={"parts": _switched(job, starting_parts(job, person), switches), "extra": extra or {}, "given_by": by},
    )
    if not created:
        row.parts = _switched(job, row.parts, switches)
        row.extra = {**row.extra, **(extra or {})}
        row.is_active = row.is_active or job != Job.JUDGE
        row.save()
    return row, created


def change_job(row: EventJob, *, switches=None, is_active=None) -> EventJob:
    row.parts = _switched(row.job, row.parts, switches)
    if is_active is not None:
        row.is_active = is_active
    row.save()
    return row


def remove_job(row: EventJob) -> None:
    """Take the job away. What they do with it (marks, attendance, the teams they mentor) must be moved or cleared first."""
    row.delete()


def let_start_events(person, by=None) -> None:
    EventStarter.objects.get_or_create(person=person, defaults={"given_by": by})


def stop_starting_events(person) -> None:
    """The events they started stay, and so does their job there."""
    EventStarter.objects.filter(person=person).delete()
