"""The Excel import steps: upload, match columns to fields, check every row, import the valid rows.

Works the same for students, faculty, organisers, volunteers and allocations. The fields come from the
event's field definitions (hackathon.fields), so custom fields can be matched too.
"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from django.db import transaction

from access.models import EventJob
from access.parts import PARTS, parts_of
from people.finder import clean_id, find
from people.models import normalise_email
from spreadsheets.reading import Table, column_letter, column_name, plain, read_table
from spreadsheets.writing import Book
from teams.models import Room, Team, TeamMember
from teams.selectors import size_limits

from . import services
from .fields import clean_value, ensure_fields


@dataclass(frozen=True)
class Sheet:
    """The words for a kind of sheet."""

    name: str
    holds: str  # what the upload page says is in it
    adds: str  # what its rows are, once they are in
    who: tuple[str, str] = ("person", "people")  # one of them, and more


SHEETS = {
    "students": Sheet("Students", "Students (one row per student)", "student(s)", ("student", "students")),
    "teams": Sheet("Teams", "Teams (one row per team, with its members)", "team(s)"),
    "faculty": Sheet("Faculty", "Faculty (judges)", "faculty", ("faculty member", "faculty members")),
    "people": Sheet("Who does what", "Organisers, volunteers and mentors (one row per person, with a Role column)", "person(s)"),
    "allocations": Sheet("Allocations", "Allocations", "allocation(s)"),
    "rooms": Sheet("Rooms", "Rooms", "room(s)"),
}
OTHER_SHEETS = {  # the same at an event that is no hackathon
    **SHEETS,
    "students": Sheet("People", "People who take part (one row per person)", "people"),
    "faculty": Sheet("Judges", "Judges (one row per person)", "judges", ("judge", "judges")),
    "people": Sheet("Who does what", "Organisers and volunteers (one row per person, with a Role column)", "people"),
    "allocations": Sheet("Who marks which team", "Which judge marks which team", "teams to mark"),
}
# The block that an event needs for a sheet, and for a column of one, to mean something (events/blocks.py).
NEEDS = {"teams": "teams", "faculty": "judges", "allocations": "judges", "rooms": "rooms"}
COLUMN_NEEDS = {"team": "teams", "team_number": "teams", "project_title": "teams", "project_description": "teams", "category": "teams",
                "room": "rooms", "rooms": "rooms", "mentor": "mentors"}
# What a sheet can say about a team, and the words that a hackathon has for some of it.
TEAM_WORDS = {"team": "Team name", "team_number": "Team number", "problem": "Problem (its title or its number)", "project_title": "Idea",
              "project_description": "About the idea", "category": "Category", "link": "Link to the slides", "room": "Room", "mentor": "Mentor"}
HACKATHON_WORDS = {
    "students": {"project_title": "Project title", "project_description": "Project description (problem statement)"},
    "teams": {"project_title": "Problem statement / project title", "project_description": "Project description", "mentor": "Mentor (faculty email)"},
}
# Where the words of these columns are saved as they are, so that they can't be longer than what fits there.
SAVED_AS = {"team": (Team, "name"), "team_number": (Team, "number"), "room": (Room, "name"), "mentor": (Team, "mentor_name")}
# Where "+ New field" adds a custom field, by import type.
NEW_FIELD_FOR = {"students": "student", "faculty": "faculty"}


def sheet_words(event, kind) -> Sheet:
    return (SHEETS if event.is_hackathon else OTHER_SHEETS)[kind]


def kinds_for(event, *, admin: bool) -> dict[str, str]:
    """The sheets that can be uploaded for this event, and what each one holds. The one that makes organisers is for admins."""
    return {kind: sheet_words(event, kind).holds for kind in SHEETS
            if (kind != "people" or admin) and (kind not in NEEDS or event.has(NEEDS[kind]))}


@dataclass
class Target:
    key: str  # the data key the import functions use: name, email, branch, f:<custom>, q:<question>, team, ...
    label: str
    required: bool = False
    aliases: list = field(default_factory=list)
    defn: object = None  # a FieldDefinition when values are checked by type
    question: object = None  # the question at sign-up that it answers
    longest: int | None = None  # how many characters fit


def targets(event, kind, user=None) -> list[Target]:
    """What a column of such a sheet can be, at this event."""
    return [target for target in _all_targets(event, kind) if target.key not in COLUMN_NEEDS or event.has(COLUMN_NEEDS[target.key])]


def _all_targets(event, kind) -> list[Target]:
    out = []
    if kind in ("students", "faculty"):
        applies = "student" if kind == "students" else "faculty"
        builtin_aliases = services.STUDENT_COLUMNS if kind == "students" else services.PERSON_COLUMNS
        for d in ensure_fields(event, applies):
            if d.builtin:
                key = "branch" if d.builtin == "department" else d.builtin
                aliases = builtin_aliases.get(key, services.PERSON_COLUMNS.get(key, [])) + [plain(d.label)]
                if kind == "students" and key in ("email", "student_id"):
                    # What tells people apart: their KL ID, which they sign in with, or where it will do their email.
                    from .models import FieldDefinition

                    required = key == "student_id" and event.needs_kl_ids
                    check = FieldDefinition(kind=d.kind, label=d.label, required=required)
                    label = d.label if required else f"{d.label} (optional)" if event.needs_kl_ids else f"{d.label} (one of the two)"
                    out.append(Target(key, label, required, aliases, check))
                    continue
                out.append(Target(key, d.label, d.required or d.always_required, aliases, d))
            else:
                out.append(Target(f"f:{d.key}", d.label, d.required, [plain(d.label), plain(d.key)], d))
        if kind == "students":
            out += _team_targets(event, kind, services.STUDENT_COLUMNS)
            for q in event.questions_asked():
                out.append(Target(f"q:{q.key}", f"Question: {q.label}", False, [plain(q.label), plain(q.key)], question=q))
    elif kind == "teams":
        from .models import FieldDefinition

        K = FieldDefinition.Kind
        out += _team_targets(event, kind, services.TEAM_COLUMNS)
        for n in range(1, size_limits(event)[1] + 1):
            lead = " (leader)" if n == 1 else ""
            for part, label, kind_ in (("name", "name", K.TEXT), ("email", "email", K.EMAIL), ("student_id", "KL ID", K.TEXT), ("phone", "phone", K.PHONE)):
                check = FieldDefinition(kind=kind_, label=f"Member {n} {label}", required=False)  # type checks only
                out.append(Target(f"m{n}_{part}", f"Member {n}{lead} {label}", False, services.member_aliases(n, part), check))
    elif kind == "rooms":
        for key, label, longest in (("name", "Room number (like L502)", _most(Room, "name")), ("capacity", "Max capacity (teams)", 4)):
            out.append(Target(key, label, key == "name", services.ROOM_COLUMNS[key], longest=longest))
    elif kind == "people":
        for key, label, required in (("name", "Name", True), ("role", f"Role ({services.roles_in_a_sheet(event)})", True),
                                     ("employee_id", "Employee ID (makes a Faculty person if new)", False),
                                     ("student_id", "KL ID (makes a Student if new)", False), ("email", "Email", False),
                                     ("phone", "Phone", False), ("rooms", "Rooms, for volunteers (like L502, L503)", False)):
            out.append(Target(key, label, required, services.JOB_COLUMNS[key]))
        for key, headers in services.switch_columns().items():
            parts = {job: known[key] for job in PARTS if key in (known := parts_of(job, event))}
            if parts:
                who = " and ".join(f"{EventJob.Job(job).label.lower()}s" for job in parts)
                out.append(Target(key, f"{next(iter(parts.values())).label} (Yes/No, for {who})", False, headers))
    else:
        judge = "Faculty (email, employee ID, login ID or name)" if event.is_hackathon else "Judge (email, employee ID or name)"
        for key, label in (("round", "Round"), ("faculty", judge),
                           ("team", "Team"), ("member", "Or a team member (email or KL ID)"), ("room", "Or a whole room")):
            out.append(Target(key, label, key == "faculty", services.ALLOCATION_COLUMNS[key]))
    return out


def _most(model, name) -> int:
    return model._meta.get_field(name).max_length


def _team_targets(event, kind, columns) -> list[Target]:
    words, columns = {**TEAM_WORDS, **(HACKATHON_WORDS[kind] if event.is_hackathon else {})}, services.columns_asked(event, columns)
    return [Target(key, label, kind == "teams" and key == "team", columns[key], longest=_most(*SAVED_AS[key]) if key in SAVED_AS else None)
            for key, label in words.items() if key in columns]


def team_mode(mapping, options) -> str:
    """How a students import forms teams: the choice on the column step, or the default for the matched columns."""
    return services.team_mode_for([k for k, i in mapping.items() if i is not None], (options or {}).get("team_mode", ""))


def no_team_rows(headers, rows, mapping, line_numbers, mode="name"):
    """[(Excel row number, their name, what tells them apart)] for the rows of people without a team name (or, by team
    number, a number), when that column is used. They are listed under "Not in a team" after the import."""
    if mapping.get(services.team_column_for(mode)) is None:
        return []
    out = []
    for n, data in zip(line_numbers, _sheet_data(headers, rows, mapping)):
        if not data[services.team_column_for(mode)]:
            student_id, email = clean_id(data.get("student_id")), normalise_email(data.get("email")) or ""
            out.append((n, data.get("name") or student_id or email, student_id or email))
    return out


def leaving_a_team(event, no_team) -> int:
    """How many of the people in those rows are in a team now, and would be taken out of it."""
    from .bulk import people_in_sheet

    in_teams = TeamMember.objects.filter(team__event=event)
    if not no_team or not in_teams.exists():
        return 0
    return in_teams.filter(registration__person__in=people_in_sheet(
        {("email" if "@" in key else "student_id", key) for _, _, key in no_team if key})).count()


def _sheet_data(headers, rows, mapping):
    return [{key: (row[i] if i < len(row) else "") for key, i in mapping.items() if i is not None} for row in rows]


def team_preview(event, headers, rows, mapping, line_numbers, mode) -> dict:
    """What the import will do with teams, before anything is saved: a one-line summary and warnings (real row numbers)."""
    column = services.team_column_for(mode)
    if mapping.get(column) is None:
        return {"summary": "", "warnings": []}
    plan = services.plan_teams(list(zip(range(2, len(rows) + 2), _sheet_data(headers, rows, mapping))), mode)
    groups = list(plan.groups.values())
    header = headers[mapping[column]] or ("Team number" if mode != "name" else "Team name")
    n = len(groups)
    if mode == "name":
        text = f"{n} team{'s' if n != 1 else ''} by {header}."
        missing = "no team name"
    else:
        existing = set(Team.objects.filter(event=event, number__in=[g.number for g in groups]).values_list("number", flat=True))
        named = sum(1 for g in groups if g.name)
        kept = sum(1 for g in groups if not g.name and g.number in existing)
        plain = n - named - kept
        parts = []
        if mode == "number_named" and mapping.get("team") is not None:
            parts.append(f"{named} named from {headers[mapping['team']] or 'the team-name column'}")
        if plain:
            parts.append(f"{plain} will be called Team <number>")
        if kept:
            parts.append(f"{kept} already here and keep{'s' if kept == 1 else ''} {'its' if kept == 1 else 'their'} name{'s' if kept != 1 else ''}")
        text = f"{n} team{'s' if n != 1 else ''} by {header}" + (": " + ", ".join(parts) if parts else "") + "."
        missing = "no team number"
    if plan.no_team:
        k = len(plan.no_team)
        one, many = sheet_words(event, "students").who
        text += f" {k} {one if k == 1 else many} {'has' if k == 1 else 'have'} {missing} and will be listed under Not in a team yet."
    return {"summary": text, "warnings": real_rows(plan.warnings, line_numbers)}


def read_item(item) -> Table:
    """The sheet that the person chose, with its headings in the row that they said."""
    return read_table(item.content, item.sheet_name, item.header_row)


def with_constants(headers, rows, mapping, constants):
    """Fields not in the sheet, with one value for every row (e.g. Department = MDIE), added as extra columns."""
    headers, rows, mapping = list(headers), [list(r) for r in rows], dict(mapping)
    for key, value in (constants or {}).items():
        if value and mapping.get(key) is None:
            mapping[key] = len(headers)
            headers.append(f"(every row) {key}")
            for r in rows:
                r.append(value)
    return headers, rows, mapping


ROW_REFERENCE = re.compile(r"\b([Rr]ows?) (\d+(?:(?:, | and )\d+)*)")


def real_rows(messages, line_numbers):
    """Turn "Row N", "row N" and "rows N, M and K" (counted in the cleaned sheet, header = 1) into the row numbers
    in the person's Excel file."""
    def one(number):
        index = int(number) - 2
        return str(line_numbers[index]) if 0 <= index < len(line_numbers) else number

    def fix(m):
        return f"{m.group(1)} " + re.sub(r"\d+", lambda n: one(n.group(0)), m.group(2))

    return [ROW_REFERENCE.sub(fix, msg) for msg in messages]


def columns_view(headers, rows, mapping):
    """One entry per Excel column: letter, header, up to 3 sample values, and the field it's used as (or None)."""
    used = {i: key for key, i in mapping.items() if i is not None}
    out = []
    for i, header in enumerate(headers):
        samples = [r[i] for r in rows if i < len(r) and r[i]][:3]
        out.append({"index": i, "letter": column_letter(i), "header": header, "samples": samples, "target": used.get(i)})
    return out


def auto_match(headers, targets_, saved=None) -> dict:
    """{target key: column index or None}: the saved mapping's header first, then by name."""
    keys = [plain(h) for h in headers]
    used, mapping = set(), {}
    for t in targets_:
        choice = None
        remembered = (saved or {}).get(t.key)
        if remembered and plain(remembered) in keys:
            choice = keys.index(plain(remembered))
        if choice is None:
            for alias in [plain(t.label)] + list(t.aliases):
                if alias in keys and keys.index(alias) not in used:
                    choice = keys.index(alias)
                    break
        if choice is not None and choice in used:
            choice = None
        mapping[t.key] = choice
        if choice is not None:
            used.add(choice)
    return mapping


def sheet_checks(headers, rows, mapping, targets_, kind, team_mode_chosen=""):
    """(errors that block the import, warnings)."""
    errors, warnings = [], []
    if not headers:
        return ["The first sheet is empty."], []
    if not rows:
        errors.append("The sheet has a header row but no data rows.")
    for t in targets_:
        if t.required and mapping.get(t.key) is None:
            errors.append(f"\"{t.label}\" is required, but no column is matched to it.")
    if kind == "students" and mapping.get("student_id") is None and mapping.get("email") is None and not errors:
        errors.append("Use a column as their KL ID or their email, so people can be told apart.")
    if kind == "teams" and not any(mapping.get(f"m1_{p}") is not None or mapping.get(f"m2_{p}") is not None for p in ("email", "student_id")):
        errors.append("Use at least one column as a member's email or KL ID, so the members can be found or added.")
    if kind == "people" and mapping.get("employee_id") is None and mapping.get("student_id") is None:
        errors.append("Match an Employee ID or a KL ID column: people are matched by employee ID, then KL ID, then email.")
    if kind == "allocations" and all(mapping.get(k) is None for k in ("room", "team", "member")):
        errors.append("Match a Team, a team member or a Room column.")
    if kind == "students" and team_mode_chosen in ("number", "number_named") and mapping.get("team_number") is None:
        errors.append("To form teams by team number, use one column as \"Team number\" (or choose Form teams by: Team name).")
    chosen = [i for i in mapping.values() if i is not None]
    for i, n in Counter(chosen).items():
        if n > 1:
            errors.append(f"Column {column_name(i, headers)} is matched to more than one field.")
    counts = Counter(plain(h) for h in headers if h)
    for name, n in counts.items():
        if n > 1:
            cols = ", ".join(column_letter(i) for i, h in enumerate(headers) if plain(h) == name)
            warnings.append(f"Columns {cols} have the same header \"{name}\". Check which one is matched.")
    for i, h in enumerate(headers):
        if not h and any(i < len(r) and r[i] for r in rows):
            warnings.append(f"Column {column_letter(i)} (column {i + 1}) has data but no header.")
    extra = [column_name(i, headers) for i, h in enumerate(headers) if h and i not in chosen]
    if extra:
        warnings.append("Not matched to any field, so ignored: " + "; ".join(extra) + ". Match them below to use them.")
    return errors, warnings


@dataclass
class Checked:
    """What an upload would do with the rows of a sheet."""

    problems: dict[int, list[str]]  # {sheet row: why it would be skipped}
    new_here: int  # how many people would be new to the event
    notes: list[str]  # what it would do that somebody should know


def row_checks(event, kind, headers, rows, mapping, targets_, options=None) -> Checked:
    """Before anything is saved: types, required values, choices, duplicates, clashes."""
    problems = defaultdict(list)
    by_key = {t.key: t for t in targets_}
    seen = defaultdict(dict)
    if kind == "students" and mapping.get("student_id") is not None:
        # The KL ID is the key: every row of a repeated ID is an error, so nobody is imported twice or half-updated.
        i = mapping["student_id"]
        lines_by_id = defaultdict(list)
        for line, row in enumerate(rows, start=2):
            value = clean_id(row[i] if i < len(row) else "")
            if value:
                lines_by_id[value.lower()].append((line, value))
        for found in lines_by_id.values():
            if len(found) > 1:
                for line, value in found:
                    others = ", ".join(str(n) for n, _ in found if n != line)
                    problems[line].append(f"Row {line}: KL ID {value} is also in row{'s' if len(found) > 2 else ''} {others}.")
    for line, row in enumerate(rows, start=2):
        for key, i in mapping.items():
            if i is None:
                continue
            t = by_key[key]
            raw = row[i] if i < len(row) else ""
            where = f"column {column_letter(i)} ({headers[i] or t.label})"
            if t.defn is not None:
                _, error = clean_value(t.defn, raw)
                if error:
                    problems[line].append(f"Row {line}, {where}: {error}.")
            elif t.required and not raw:
                problems[line].append(f"Row {line}, {where}: required, but empty.")
            elif t.longest and len(raw) > t.longest:
                problems[line].append(f"Row {line}, {where}: too long. It has {len(raw)} characters, and {t.longest} is the most.")
            part = key.split("_", 1)[1] if kind == "teams" and re.match(r"m\d+_", key) else key
            if part == "student_id" and kind == "students":
                continue  # checked above, for every row of a repeated ID
            if part in ("email", "student_id", "employee_id") and raw and kind not in ("allocations", "rooms"):
                value = normalise_email(raw) if part == "email" else clean_id(raw).lower()
                if value in seen[part] and seen[part][value] != (line, key):
                    problems[line].append(f"Row {line}, {where}: \"{raw}\" is also in row {seen[part][value][0]}.")
                else:
                    seen[part][value] = (line, key)
        if kind in ("students", "faculty"):
            data = {k: (row[i] if i is not None and i < len(row) else "") for k, i in mapping.items()}
            match = find(email=data.get("email"), student_id=data.get("student_id"), employee_id=data.get("employee_id"),
                         id_first=kind == "students")
            if match.problem:
                problems[line].append(f"Row {line}: {match.problem}.")
    # What the import itself would refuse (unknown round, a mentor judging their team, ...), tried and rolled back.
    report = _dry_run(event, kind, mapping, rows, headers, skip=set(problems), options=options)
    for message in report.problems:
        m = re.match(r"Row (\d+)", message)
        if m:
            problems[int(m.group(1))].append(message)
    return Checked(dict(problems), len(set(report.added)), report.warnings)


class _Rollback(Exception):
    pass


def _columns(mapping):
    return {i: key for key, i in mapping.items() if i is not None}


def replacing(kind, options) -> bool:
    from .bulk import REPLACE_KINDS

    return kind in REPLACE_KINDS and bool((options or {}).get("replace"))


def _run(event, kind, table, mapping, only_rows, user, options=None, keys=None):
    """The import, and with "Replace the old list" the removal of old rows: teams before the import (the sheet makes
    them again), students and faculty after it (those not in the sheet)."""
    from . import bulk

    if not replacing(kind, options) or keys is None:
        return _import(event, kind, table, mapping, only_rows, user, options)
    if kind == "teams":
        plan = bulk.apply_replace(event, kind, keys, by=user)
        report = _import(event, kind, table, mapping, only_rows, user, options)
    else:
        report = _import(event, kind, table, mapping, only_rows, user, options)
        plan = bulk.apply_replace(event, kind, keys, by=user)
    report.removed = [bulk._label(r) for r in plan.remove]
    report.kept = [f"{bulk._label(r)}: {why}" for r, why in plan.keep]
    return report


def _import(event, kind, table, mapping, only_rows, user, options=None):
    columns = _columns(mapping)
    if kind == "students":
        return services.import_students(event, table, by=user, columns=columns, only_rows=only_rows,
                                        team_mode=team_mode(mapping, options))
    if kind == "faculty":
        return services.import_faculty(event, table, by=user, columns=columns, only_rows=only_rows)
    if kind == "people":
        return services.import_people(event, table, by=user, columns=columns, only_rows=only_rows)
    if kind == "rooms":
        return services.import_rooms(event, table, columns=columns, only_rows=only_rows)
    if kind == "teams":
        return services.import_teams(event, table, by=user, columns=columns, only_rows=only_rows)
    return services.import_allocations(event, table, columns=columns, only_rows=only_rows)


def _dry_run(event, kind, mapping, rows, headers, skip, options=None):
    """Run the import inside a transaction that is always rolled back, to collect its row problems."""
    from .bulk import sheet_keys

    keys = sheet_keys(kind, headers, rows, mapping) if replacing(kind, options) else None
    only = {line for line in range(2, len(rows) + 2) if line not in skip}
    result = services.ImportReport()
    try:
        with transaction.atomic():
            result = _run(event, kind, Table(headers, rows, []), mapping, only, None, options, keys)
            raise _Rollback
    except _Rollback:
        pass
    return result


def run_import(upload, mapping, only_rows, user):
    headers, rows, numbers = read_item(upload)
    headers, rows, mapping = with_constants(headers, rows, mapping, upload.constants)
    from .bulk import sheet_keys

    keys = sheet_keys(upload.kind, headers, rows, mapping) if replacing(upload.kind, upload.options) else None
    return _run(upload.event, upload.kind, Table(headers, rows, numbers), mapping, only_rows, user, upload.options, keys)


def remember(event, kind, headers, mapping):
    from .models import ImportMapping

    saved = {key: headers[i] for key, i in mapping.items() if i is not None and i < len(headers)}
    ImportMapping.objects.update_or_create(event=event, kind=kind, defaults={"mapping": saved})


def saved_mapping(event, kind) -> dict:
    from .models import ImportMapping

    row = ImportMapping.objects.filter(event=event, kind=kind).first()
    return row.mapping if row else {}


def skipped_rows(upload) -> bytes:
    """An Excel file of the rows that were not imported, each with its number and why, to put right and upload again."""
    headers, rows, numbers = read_item(upload)
    by_number = dict(zip(numbers, rows))
    skipped = sorted((int(number), reasons) for number, reasons in upload.result.get("skipped", {}).items())
    book = Book()
    book.add("Skipped rows", ["Sheet row", "Why it was skipped", *headers],
             [[number, " ".join(reasons), *by_number.get(number, [])] for number, reasons in skipped], text_columns=headers)
    return book.content()
