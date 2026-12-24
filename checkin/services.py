"""The scanner at the door of an event with a pass. Whoever shows a pass, or is found by a search, gets a tick on the list of
names (attendance/services.py). Every attempt is in the log, also the ones that found nobody."""

from dataclasses import dataclass, field

import pgtrigger
from django.db import transaction
from django.db.models import Q

from attendance.models import AttendanceList, Presence
from attendance.selectors import with_presence
from attendance.services import AttendanceError, note
from registrations.models import Registration, normalise_pass_code

from .models import ScanLog

How, Outcome = Presence.How, ScanLog.Outcome
FOUND_AT_ONCE = 12


@dataclass
class DoorResult:
    """What the door screen shows: a colour, a word and the holder's name."""

    outcome: str
    registration: Registration | None = None
    presence: Presence | None = None
    matches: list = field(default_factory=list)
    message: str = ""

    @property
    def tone(self) -> str:
        return {Outcome.CHECKED_IN: "ok", Outcome.ALREADY: "warn", Outcome.SEARCH: "info"}.get(self.outcome, "stop")


def _log(on, raw, result, *, by, gate, device) -> DoorResult:
    ScanLog.objects.create(event=on.event, raw_input=(raw or "")[:200], outcome=result.outcome, registration=result.registration,
                           gate=gate[:30], device=device[:200], scanned_by=by)
    return result


def _check_in(on, registration, *, how, by, gate) -> DoorResult:
    try:
        presence, is_new = note(on, registration, True, by=by, how=how, gate=gate)
    except AttendanceError:
        return DoorResult(Outcome.CANCELLED, registration, message="This registration was cancelled.")
    return DoorResult(Outcome.CHECKED_IN if is_new else Outcome.ALREADY, registration, presence)


def _with_pass(on, code, *, by, gate) -> DoorResult:
    registration = Registration.objects.select_related("person", "event").filter(pass_code=code).first()
    if registration is None:
        return DoorResult(Outcome.NOT_FOUND, message="No pass has this code.")
    if registration.event_id != on.event_id:
        return DoorResult(Outcome.WRONG_EVENT, registration, message=f"This pass is for {registration.event.title}.")
    return _check_in(on, registration, how=How.SCAN, by=by, gate=gate)


def scan(on: AttendanceList, raw: str, *, by, gate: str = "", device: str = "") -> DoorResult:
    """One box: a scanned or typed pass code, otherwise a search."""
    if code := normalise_pass_code(raw):
        result = _with_pass(on, code, by=by, gate=gate)
    elif matches := search(on, raw):
        result = DoorResult(Outcome.SEARCH, matches=matches)
    else:
        result = DoorResult(Outcome.NOT_FOUND, message="Nobody registered matches that.")
    return _log(on, raw, result, by=by, gate=gate, device=device)


def check_in_found(on, registration, *, by, gate="", device="") -> DoorResult:
    """Someone who was picked from the names that a search found."""
    result = _check_in(on, registration, how=How.SEARCH, by=by, gate=gate)
    return _log(on, f"search: {registration.person}", result, by=by, gate=gate, device=device)


def search(on, text: str) -> list[Registration]:
    """The people of the event with this name, phone, email or KL ID."""
    text = (text or "").strip()
    if len(text) < 3:
        return []
    digits = "".join(ch for ch in text if ch.isdigit())
    like = (Q(person__full_name__icontains=text) | Q(person__email__icontains=text) | Q(person__kl_email__icontains=text)
            | Q(person__contact_email__icontains=text) | Q(person__student_id__iexact=text))
    if len(digits) >= 6:
        like |= Q(person__phone__contains=digits[-10:]) | Q(person__student_id__startswith=digits)
    return with_presence(on, on.event.registrations.filter(like))[:FOUND_AT_ONCE]


@transaction.atomic
def forget(registrations) -> None:
    """Take these people out of the log, for when they are taken out of an event for good."""
    with pgtrigger.ignore("checkin.ScanLog:scan_log_append_only"):
        ScanLog.objects.filter(registration__in=registrations).delete()
