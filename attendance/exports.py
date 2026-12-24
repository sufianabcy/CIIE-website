"""The Excel files about who came."""

from django.utils import timezone

from events.exports import PERSON_HEADERS, id_label, name_of, only_if_filled, person_columns
from hackathon.models import team_number_order

from .models import ChangeRequest, Presence
from .selectors import classrooms, first_presences, lists_of, people_on

NUMBERS = ["Phone", "KL ID", "Team no"]  # they stay text


def attendance_workbook(event, book) -> None:
    if event.has("rooms"):
        rows = sorted(classrooms(event), key=lambda row: (row.list.opens_at, row.list.room.name))
        _by_session(rows, book)
        _by_student(event, rows, book)
        _by_classroom(rows, book)
        _every_mark(event, rows, book)
        _requests(event, book)
    else:
        lists = lists_of(event)
        _everyone(event, lists, book)
        _every_tick(event, lists, book)


def handoff_workbook(event, book) -> None:
    """The attendance hand-off for points: a row for everyone who came, KL IDs first."""
    rows = []
    for presence in first_presences(event):
        p = presence.registration.person
        rows.append([p.student_id, p.full_name, p.kl_email or p.email or "", event.title, timezone.localdate(event.starts_at),
                     "Yes" if event.earns_points else "No", event.points_note, presence.get_how_display()])
    book.add("Attendance hand-off", ["KL ID", "Name", "Email", "Event", "Event date", "Earns points", "Points note", "How checked in"],
             sorted(rows, key=lambda row: row[:2]), text_columns=NUMBERS)


def _team_by_team(places) -> list:
    """These registrations by name, team by team."""
    places = places.select_related("person", "team_membership__team__room")
    return sorted(places, key=lambda place: (place.team is None, team_number_order(place.team) if place.team else (), name_of(place.person).lower()))


# --- Lists of the whole event -----------------------------------------------------------------------


def _everyone(event, lists, book) -> None:
    """Everyone who has a place, and whether they came. With more than one list there is a column for each."""
    noted = {(one.list_id, one.registration_id): one for one in Presence.objects.filter(list__in=lists).select_related("by")}
    on_it = {one.pk: set(people_on(one).values_list("pk", flat=True)) for one in lists}
    several, code = len(lists) > 1, id_label(event)
    rows = []
    for place in _team_by_team(event.registrations.with_a_place()):
        ticks = [noted.get((one.pk, place.pk)) for one in lists]
        here = [bool(tick and tick.is_here) for tick in ticks]
        if several:
            details = [("Yes" if is_here else "No") if place.pk in on_it[one.pk] else "" for one, is_here in zip(lists, here)]
        elif any(here):
            details = [ticks[0].at, ticks[0].get_how_display(), ticks[0].gate, name_of(ticks[0].by)]
        else:
            details = [None, "", "", ""]
        rows.append([*person_columns(place.person), place.team.name if place.team else "", "Yes" if any(here) else "No",
                     *details, place.pass_code_display])
    details = [one.label for one in lists] if several else ["Ticked at", "How", "Gate", "Ticked by"]
    book.add("Attendance", [*PERSON_HEADERS, "Team", "Came", *details, code], rows, text_columns=[*NUMBERS, code],
             if_filled=only_if_filled(event))


def _every_tick(event, lists, book) -> None:
    """In the order they were given, also the ones that were taken away again."""
    names = {one.pk: one.label for one in lists} if len(lists) > 1 else {}
    ticks = Presence.pgh_event_model.objects.filter(list__in=lists).select_related("registration__person", "by").order_by("at", "pgh_id")
    rows = [[tick.at, name_of(tick.registration.person), tick.registration.person.student_id, names.get(tick.list_id, ""),
             "Here" if tick.is_here else "Taken away", tick.get_how_display() if tick.is_here else "", tick.gate, name_of(tick.by), tick.note]
            for tick in ticks]
    book.add("Every tick", ["When", "Name", "KL ID", "List", "Tick", "How", "Gate", "By", "Why"], rows, text_columns=NUMBERS,
             if_filled={"List", "Why", *only_if_filled(event)})


# --- Classrooms -------------------------------------------------------------------------------------
# rows: how each classroom's list stands (selectors.Classroom), in the order in which they opened


def _mark(presence) -> str:
    return "Not marked" if presence is None else "Present" if presence.is_here else "Absent"


def _counts(row) -> list[int]:
    absent = row.how_many(False)
    return [row.total, row.here, absent, row.total - row.here - absent]


def _percent(part, whole) -> int | None:
    return round(part * 100 / whole) if whole else None


def _team_columns(team) -> list[str]:
    return [team.number, team.name] if team else ["", ""]


def _by_session(rows, book) -> None:
    book.add("By session", ["Session", "Classroom", "Opens", "Expires", "State", "Students", "Present", "Absent", "Not marked", "Made by"],
             [[row.list.name, row.list.room.name, row.list.opens_at, row.list.closes_at, row.list.state.capitalize(), *_counts(row),
               name_of(row.list.created_by)] for row in rows])


def _by_student(event, rows, book) -> None:
    """A row for everyone who was on a classroom's list, also when they left it since, with a column for each list."""
    ids = {pk for row in rows for pk in row.people}
    lines = []
    for place in _team_by_team(event.registrations.filter(pk__in=ids)):
        marks = [_mark(row.people[place.pk]) if place.pk in row.people else "" for row in rows]
        present, sessions = marks.count("Present"), len(marks) - marks.count("")
        lines.append([name_of(place.person), place.person.student_id, *_team_columns(place.team),
                      place.team.room.name if place.team and place.team.room else "", *marks, present, sessions, _percent(present, sessions)])
    book.add("By student", ["Name", "KL ID", "Team no", "Team", "Classroom", *(f"{row.list.name} · {row.list.room.name}" for row in rows),
                            "Present", "Sessions", "Present %"], lines, text_columns=NUMBERS)


def _by_classroom(rows, book) -> None:
    book.add("By classroom", ["Classroom", "Session", "Opens", "Students", "Present", "Absent", "Not marked", "Present %"],
             [[row.list.room.name, row.list.name, row.list.opens_at, *_counts(row), _percent(row.here, row.total)]
              for row in sorted(rows, key=lambda row: row.list.room.name)])


def _every_mark(event, rows, book) -> None:
    people = {place.pk: place.person for place in event.registrations.select_related("person")}
    lines = [[row.list.name, row.list.room.name, name_of(people[pk]), people[pk].student_id, *_team_columns(mark.team), _mark(mark),
              mark.get_how_display(), name_of(mark.by), mark.at] for row in rows for pk, mark in row.people.items() if mark]
    book.add("Every mark", ["Session", "Classroom", "Name", "KL ID", "Team no", "Team", "Mark", "How", "Marked by", "Marked at"],
             sorted(lines, key=lambda line: line[:3]), text_columns=NUMBERS)


def _requests(event, book) -> None:
    """What the admins were asked to change, and what they said."""
    asked = ChangeRequest.objects.filter(list__event=event).select_related("list__room", "registration__person", "requested_by", "decided_by")
    book.add("Requests", ["Session", "Classroom", "Student", "KL ID", "What happened", "Asked for", "Note", "Asked by", "Asked at",
                          "Decision", "Decided by", "Decided at", "Admin note"],
             [[one.list.name, one.list.room.name, name_of(one.registration.person), one.registration.person.student_id, one.get_kind_display(),
               "Present" if one.want_here else "Absent", one.note, name_of(one.requested_by), one.requested_at, one.get_status_display(),
               name_of(one.decided_by), one.decided_at, one.decision_note] for one in asked], text_columns=NUMBERS)
