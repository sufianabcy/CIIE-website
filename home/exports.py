"""The Excel files that an event can have, each made by the module it is about, and the page that downloads one."""

from collections.abc import Callable
from dataclasses import dataclass

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.urls import reverse
from django.utils import timezone

from access.rules import must
from access.selectors import event_for
from attendance.exports import attendance_workbook, handoff_workbook
from events.exports import about_this_file
from hackathon.exports import staff_sheet, teams_workbook
from judging.exports import allocations_workbook, marks_workbook
from registrations.exports import registrations_workbook
from results.exports import results_workbook
from spreadsheets.writing import Book, download
from times.exports import has_times, times_workbook


@dataclass(frozen=True)
class File:
    label: str
    fill: Callable  # fill(event, book) puts the sheets in the book
    needs: str = ""  # the block that it is about


def _who_marks(event, book) -> None:
    allocations_workbook(event, book)
    staff_sheet(event, book)


FILES = {
    "registrations": File("Registrations", registrations_workbook),
    "teams": File("Teams, rooms and mentors", teams_workbook, "teams"),
    "times": File("When each team is on", times_workbook, "times"),
    "allocations": File("Who marks which team", _who_marks, "judges"),
    "marks": File("Marks by round", marks_workbook, "judges"),
    "attendance": File("Attendance", attendance_workbook, "names"),
    "results": File("Results", results_workbook, "winners"),
    "attendance-handoff": File("Attendance hand-off", handoff_workbook, "names"),
}


def files_of(event) -> list[str]:
    """The names of the Excel files that this event can have. The hand-off for points is for events where names are ticked, and
    there is no list of times before a team has one."""
    left_out = {name for name, is_there in (("attendance-handoff", event.has_name_lists), ("times", has_times(event))) if not is_there}
    return [name for name, file in FILES.items() if name not in left_out and (not file.needs or event.has(file.needs))]


def files_for(event, rights) -> list[tuple[str, str]]:
    """[(name, address)]: the Excel files of this event that someone may download."""
    if not rights.can("download"):
        return []
    return [("Teams" if name == "teams" and not event.has("rooms") else FILES[name].label, reverse("event_export", args=[event.slug, name]))
            for name in files_of(event) if name != "marks" or rights.can("see_marks")]


def build_export(event, name: str, user) -> tuple[str, bytes]:
    """(what the file is called, what is in it)"""
    book = Book()
    FILES[name].fill(event, book)
    about_this_file(book, event, FILES[name].label, user)
    practice = "-PRACTICE" if event.is_practice else ""
    return f"{event.slug}{practice}-{name}-{timezone.localtime():%Y-%m-%d-%H%M}.xlsx", book.content()


@login_required
def export(request, slug, kind):
    event = event_for(request.user, slug, "download")
    if kind == "marks":
        must(request.user, "see_marks", event)
    if kind not in files_of(event):
        raise Http404
    return download(*build_export(event, kind, request.user))
