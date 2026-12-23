"""The Excel files of an event. Each one says it is a copy, not the record."""

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.urls import reverse
from django.utils import timezone

from access.rules import must
from access.selectors import event_for
from checkin.models import CheckIn
from registrations.answers import answers_of
from results.models import Result
from spreadsheets.writing import Book, download

from .models import Event


def _who(person):
    return person.full_name or person.email if person else ""


def about_this_file(book, event, kind, user) -> None:
    book.add_words("About this file", [
        ("This file is a copy, not the record.", ""),
        ("The record lives in the portal. Fix mistakes there, then export again.", ""),
        ("Event", event.title),
        ("Event date", event.starts_at),
        ("File", kind),
        ("Exported at", timezone.now()),
        ("Exported by", _who(user)),
        ("Practice event", "Yes: keep out of reports" if event.is_practice else "No"),
        ("Portal", settings.SITE_URL),
    ])


def only_if_filled(event) -> set[str]:
    """What not every event has. The sheets of a hackathon always have the same columns."""
    return set() if event.is_hackathon else {
        "Gate", "Team", "Team no", "Block", "Floor", "Room", "Mentor", "Project title", "Project description", "Category", "Members' KL IDs",
        "Self-score", "Self-score gap (faculty % minus self-score %)", "Red flags", "Recommendation", "Recommends advancing anyway",
    }


def id_label(event) -> str:
    """The unique code of a place at the event. Where nobody has a pass, it is only a number to tell people apart."""
    return "Pass code" if event.has("pass") else "Registration ID"


def person_columns(p):
    return [p.full_name, p.email or "", p.phone, p.institution, p.branch, p.year_of_study, p.student_id, "Yes" if p.is_kl_verified else "No"]


def _team_name(registration) -> str:
    membership = getattr(registration, "team_membership", None)
    return membership.team.name if membership else ""


PERSON_HEADERS = ["Name", "Email", "Phone", "Institution", "Branch", "Year", "KL ID", "KL verified"]


def registrations_workbook(event, book):
    questions = list(event.questions.all())
    code = id_label(event)
    headers = [code, "Status", "Source", "Registered at"] + PERSON_HEADERS + ["Form version"]
    headers += [f"{q.label} [{q.key}]" for q in questions]
    rows = []
    for r in event.registrations.select_related("person").order_by("created_at"):
        rows.append([r.pass_code_display, r.get_status_display(), r.get_source_display(), r.created_at, *person_columns(r.person),
                     r.form_version, *(answer.text for answer in answers_of(r, questions))])
    book.add("Registrations", headers, rows, text_columns=["Phone", "KL ID", code])


def attendance_workbook(event, book):
    code = id_label(event)
    headers = PERSON_HEADERS + ["Team", "How", "Gate", "Checked in at", "Checked in by", "Recorded at", code]
    checkins = CheckIn.objects.filter(event=event).select_related(
        "registration__person", "registration__team_membership__team", "checked_in_by", "undone_by"
    )
    rows = []
    undone = []
    for c in checkins.order_by("checked_in_at"):
        base = person_columns(c.registration.person) + [
            _team_name(c.registration), c.get_method_display(), c.gate, c.checked_in_at, _who(c.checked_in_by), c.recorded_at,
            c.registration.pass_code_display,
        ]
        if c.undone_at:
            undone.append(base + [c.undone_at, _who(c.undone_by), c.undo_reason])
        else:
            rows.append(base)
    book.add("Attendance", headers, rows, text_columns=["Phone", "KL ID", code], if_filled=only_if_filled(event))
    book.add("Undone check-ins", headers + ["Undone at", "Undone by", "Reason"], undone, text_columns=["Phone", "KL ID", code],
             if_filled=only_if_filled(event))


def results_workbook(event, book):
    in_teams = event.has("teams")
    headers = ["Rank", "Position", "Status"] + ["Team"] * in_teams + PERSON_HEADERS + ["Note", "Drafted by", "Checked by", "Published at"]
    rows = []
    for r in Result.objects.filter(event=event).select_related("registration__person", "registration__team_membership__team", "drafted_by", "checked_by"):
        rows.append(
            [r.rank, r.position, r.get_status_display()]
            + [_team_name(r.registration)] * in_teams
            + person_columns(r.registration.person)
            + [r.note, _who(r.drafted_by), _who(r.checked_by), r.published_at]
        )
    book.add("Results", headers, rows, text_columns=["Phone", "KL ID"])


def handoff_workbook(event, book):
    """The attendance hand-off for points: one row per attendee, KL IDs first."""
    headers = ["KL ID", "Name", "Email", "Event", "Event date", "Earns points", "Points note", "How checked in"]
    rows = []
    checkins = (
        CheckIn.objects.filter(event=event, undone_at__isnull=True)
        .select_related("registration__person")
        .order_by("registration__person__student_id", "registration__person__full_name")
    )
    for c in checkins:
        p = c.registration.person
        rows.append(
            [p.student_id, p.full_name, p.kl_email or p.email or "", event.title, timezone.localdate(event.starts_at),
             "Yes" if event.earns_points else "No", event.points_note, c.get_method_display()]
        )
    book.add("Attendance hand-off", headers, rows, text_columns=["KL ID"])


def marks_workbook(event, book):
    from hackathon.exports import marks_workbook as build

    build(event, book)


def allocations_workbook(event, book):
    from hackathon.exports import allocations_workbook as build

    build(event, book)


def teams_workbook(event, book):
    from hackathon.exports import teams_workbook as build

    build(event, book)


EXPORTS = {
    "registrations": ("Registrations", registrations_workbook),
    "teams": ("Teams, rooms and mentors", teams_workbook),
    "allocations": ("Who marks which team", allocations_workbook),
    "marks": ("Marks by round", marks_workbook),
    "attendance": ("Attendance", attendance_workbook),
    "results": ("Results", results_workbook),
    "attendance-handoff": ("Attendance hand-off", handoff_workbook),
}


NEEDS = {"teams": "teams", "allocations": "judges", "marks": "judges", "results": "winners"}  # {file: the block it is about}
ONE_LIST = {"attendance", "attendance-handoff"}  # with rooms, attendance is taken room by room and has files of its own


def exports_of(event) -> list[str]:
    """The names of the Excel files that this event can have."""
    return [name for name in EXPORTS if (name not in NEEDS or event.has(NEEDS[name])) and (name not in ONE_LIST or event.has_one_list)]


def files_for(event, rights) -> list[tuple[str, str]]:
    """[(name, address)]: the Excel files of this event that someone may download."""
    if not rights.can("download"):
        return []
    return [("Teams" if name == "teams" and not event.has("rooms") else EXPORTS[name][0], reverse("event_export", args=[event.slug, name]))
            for name in exports_of(event) if name != "marks" or rights.can("see_marks")]


def build_export(event: Event, kind: str, user) -> tuple[str, bytes]:
    label, builder = EXPORTS[kind]
    book = Book()
    builder(event, book)
    about_this_file(book, event, label, user)
    stamp = timezone.localtime().strftime("%Y-%m-%d-%H%M")
    practice = "-PRACTICE" if event.is_practice else ""
    return f"{event.slug}{practice}-{kind}-{stamp}.xlsx", book.content()


@login_required
def export(request, slug, kind):
    event = event_for(request.user, slug, "download")
    if kind == "marks":
        must(request.user, "see_marks", event)
    if kind not in exports_of(event):
        raise Http404
    return download(*build_export(event, kind, request.user))
