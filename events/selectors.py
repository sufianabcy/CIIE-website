"""Looking things up about events."""

from dataclasses import dataclass

from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.formats import date_format

from checkin.models import CheckIn
from registrations.models import Registration
from results.models import Result

from .models import ADDED_BY_ORGANISERS


def _how_many(rows) -> Coalesce:
    """How many of these rows each event has. A small query of its own, because joining two lists to an event pairs up
    all their rows."""
    return Coalesce(Subquery(rows.filter(event=OuterRef("pk")).order_by().values("event").annotate(n=Count("pk")).values("n")), 0)


def with_counts(events):
    """These events, each with .registered (who has a place) and .checked_in (who was marked as here)."""
    return events.annotate(
        registered=_how_many(Registration.objects.filter(status=Registration.Status.CONFIRMED)),
        checked_in=_how_many(CheckIn.objects.filter(undone_at__isnull=True)),
    )


def places(event):
    """Everyone who has a place at the event."""
    return event.registrations.filter(status=Registration.Status.CONFIRMED)


@dataclass
class Answer:
    """What one page of a new event says, to look at once more before anyone else sees it."""

    title: str
    page: str  # the name of the page's address, to change it there
    lines: list[str]
    warning: str = ""


def answers_of(event) -> list[Answer]:
    now = timezone.now()
    return [
        Answer("What", "event_what", [event.title, event.kind.name, event.summary]),
        Answer("When and where", "event_when", [event.when, event.venue],
               "That is in the past." if event.starts_at < now else "" if event.venue else "No place yet. You can add it later too."),
        Answer("Who can come", "event_who", _who_can_come(event),
               "Sign-up is over by then, so nobody can sign up." if event.registration_enabled and event.registration_closes < now else ""),
    ]


def _who_can_come(event) -> list[str]:
    lines = [ADDED_BY_ORGANISERS]
    if event.registration_enabled:
        opens = _day_and_time(event.registration_opens_at) if event.registration_opens_at else "right away"
        closes = _day_and_time(event.registration_closes_at) if event.registration_closes_at else "when the event is over"
        lines = [event.who_signs_up, f"Sign-up opens: {opens}", f"Sign-up closes: {closes}"]
    if event.has("teams"):
        smallest, largest = event.team_size_min, event.team_size_max
        lines.append(f"In teams of {smallest}" if smallest == largest else f"In teams of {smallest} to {largest}")
    return lines


def _day_and_time(moment) -> str:
    return date_format(timezone.localtime(moment), "D j M Y, g:i A")


# --- The report -------------------------------------------------------------------------------------


def report_numbers(event) -> dict:
    here = event.checkins.filter(undone_at__isnull=True)
    by_method = dict(here.values_list("method").annotate(n=Count("id")).values_list("method", "n"))
    return {
        "registered_online": places(event).filter(source__in=Registration.SEAT_SOURCES).count(),
        "walk_ins": by_method.get(CheckIn.Method.WALK_IN, 0),
        "manual_adds": by_method.get(CheckIn.Method.MANUAL_ADD, 0),
        "scanned": by_method.get(CheckIn.Method.SCAN, 0),
        "found_by_search": by_method.get(CheckIn.Method.SEARCH, 0),
        "ticked": by_method.get(CheckIn.Method.LIST, 0),
        "backfilled": by_method.get(CheckIn.Method.BACKFILL, 0),
        "attended": here.count(),
        "kl_attended": here.filter(registration__person__kl_verified_at__isnull=False).count(),
        "results_published": event.results.filter(status=Result.Status.PUBLISHED).count(),
        "results_waiting": event.results.exclude(status=Result.Status.PUBLISHED).count(),
    }


def missing_in_report(event, numbers) -> list[str]:
    """What the report still needs, in words."""
    boxes = {
        "Organising unit": event.unit, "Academic year": event.academic_year,
        "Faculty in charge": event.faculty_in_charge_name, "Faculty in charge ID": event.faculty_in_charge_id,
        "Student lead": event.student_lead_name, "Student lead ID": event.student_lead_id,
        "Time slot": event.time_slot, "Venue": event.venue,
    }
    missing = [name for name, value in boxes.items() if not value]
    if event.is_over and numbers["attended"] == 0:
        missing.append("Attendance (nobody is checked in)")
    if numbers["results_waiting"]:
        missing.append(f"{numbers['results_waiting']} result(s) not yet checked and published")
    return missing
