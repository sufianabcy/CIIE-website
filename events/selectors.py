"""Looking things up about events."""

from collections import Counter
from dataclasses import dataclass

from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.formats import date_format

from attendance.models import Presence
from attendance.selectors import came_when, first_presences
from registrations.models import Registration
from results.models import Result
from teams.selectors import rules_of

from .models import Event


def _how_many(rows) -> Coalesce:
    """How many of these rows each event has. A small query of its own, because joining two lists to an event pairs up
    all their rows."""
    return Coalesce(Subquery(rows.filter(event=OuterRef("pk")).order_by().values("event").annotate(n=Count("pk")).values("n")), 0)


def with_counts(events):
    """These events, each with .registered (how many people have a place) and .came (how many of them were there)."""
    have_a_place = Registration.objects.with_a_place()
    return events.annotate(registered=_how_many(have_a_place), came=_how_many(have_a_place.who_came()))


def places(event):
    """Everyone who has a place at the event."""
    return event.registrations.with_a_place()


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
    what, meaning = event.in_words(event.entry)
    lines = [what]
    if event.entry == Event.Entry.SIGN_UP:
        opens = _day_and_time(event.registration_opens_at) if event.registration_opens_at else "right away"
        closes = _day_and_time(event.registration_closes_at) if event.registration_closes_at else "when the event is over"
        lines += [f"Sign-up opens: {opens}", f"Sign-up closes: {closes}"]
    elif event.is_walk_in:
        lines.append(meaning)
    if event.has("teams"):
        lines.append(f"In teams of {rules_of(event).size}")
    return lines


def _day_and_time(moment) -> str:
    return date_format(timezone.localtime(moment), "D j M Y, g:i A")


# --- The report -------------------------------------------------------------------------------------


def report_numbers(event) -> dict:
    """What the report counts. Whoever came counts once, on however many lists they were ticked."""
    came = first_presences(event)
    how = Counter(presence.how for presence in came)
    return {
        "registered_online": places(event).filter(source__in=Registration.SEAT_SOURCES).count(),
        "attended": len(came),
        "kl_attended": sum(person.is_from_kl and not person.is_faculty for person in (presence.registration.person for presence in came)),
        "each_time": came_when(event),
        "how": [(label, how[key]) for key, label in Presence.How.choices if how[key]],  # as they were noted first
        "winners_waiting": event.results.exclude(status=Result.Status.PUBLISHED).count(),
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
        missing.append("Attendance (nobody was marked as here)")
    if numbers["winners_waiting"]:
        missing.append("The winners (someone still has to look at them once more)")
    return missing
