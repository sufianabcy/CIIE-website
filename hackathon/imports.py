"""The Excel import steps: upload, match columns to fields, check every row, import the valid rows.

Works the same for students, faculty, organisers, volunteers and allocations. The fields come from the
event's field definitions (hackathon.fields), so custom fields can be matched too.
"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from io import BytesIO

from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower
from openpyxl.utils import get_column_letter

from access.models import EventJob
from access.parts import PARTS, parts_of
from people.finder import clean_id, find
from people.models import normalise_email

from . import services
from .fields import clean_value, ensure_fields
from .models import TeamMember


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


def _k(text) -> str:
    return services._key(text)


def col_name(i: int, headers) -> str:
    header = headers[i] if i < len(headers) else ""
    return f"{get_column_letter(i + 1)} (column {i + 1}): {header or '(no header)'}"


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
                aliases = builtin_aliases.get(key, services.PERSON_COLUMNS.get(key, [])) + [_k(d.label)]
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
                out.append(Target(f"f:{d.key}", d.label, d.required, [_k(d.label), _k(d.key)], d))
        if kind == "students":
            if not event.needs_kl_ids:
                out.append(Target("institution", "College", False, services.STUDENT_COLUMNS["institution"]))
            for key, label in (("team", "Team name"), ("team_number", "Team number"), ("project_title", "Project title"),
                               ("project_description", "Project description (problem statement)"), ("category", "Category"),
                               ("room", "Room"), ("mentor", "Mentor")):
                out.append(Target(key, label, False, services.STUDENT_COLUMNS[key]))
            for q in event.questions_asked():
                out.append(Target(f"q:{q.key}", f"Question: {q.label}", False, [_k(q.label), _k(q.key)], question=q))
    elif kind == "teams":
        from .models import FieldDefinition

        K = FieldDefinition.Kind
        for key, label in (("team", "Team name"), ("project_title", "Problem statement / project title"),
                           ("project_description", "Project description"), ("room", "Room"), ("mentor", "Mentor (faculty email)")):
            out.append(Target(key, label, key == "team", services.TEAM_COLUMNS[key]))
        for n in range(1, (event.team_size_max or 6) + 1):
            lead = " (leader)" if n == 1 else ""
            for part, label, kind_ in (("name", "name", K.TEXT), ("email", "email", K.EMAIL), ("student_id", "KL ID", K.TEXT), ("phone", "phone", K.PHONE)):
                check = FieldDefinition(kind=kind_, label=f"Member {n} {label}", required=False)  # type checks only
                out.append(Target(f"m{n}_{part}", f"Member {n}{lead} {label}", False, services.member_aliases(n, part), check))
    elif kind == "rooms":
        for key, label in (("name", "Room number (like L502)"), ("capacity", "Max capacity (teams)")):
            out.append(Target(key, label, key == "name", services.ROOM_COLUMNS[key]))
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


def sheets(content) -> list[str]:
    from openpyxl import load_workbook

    try:
        return load_workbook(BytesIO(bytes(content)), read_only=True).sheetnames
    except Exception as exc:  # noqa: BLE001
        raise services.ImportFileError("That file could not be read as Excel (.xlsx).") from exc


def read_sheet(content, sheet_name="", header_row=0):
    """(headers, rows, real row numbers) for the chosen sheet, starting at the chosen header row (1-based; 0 = first non-empty)."""
    from openpyxl import load_workbook

    try:
        # Not read-only: a read-only workbook can't see merged cells (see _unmerged_rows).
        wb = load_workbook(BytesIO(bytes(content)), data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise services.ImportFileError("That file could not be read as Excel (.xlsx).") from exc
    ws = wb[sheet_name] if sheet_name in wb.sheetnames else wb.worksheets[0]
    raw = [(n, [services._cell(v) for v in row]) for n, row in enumerate(_unmerged_rows(ws), start=1)]
    if header_row:
        raw = [(n, r) for n, r in raw if n >= header_row]
        if raw and not any(raw[0][1]):
            raw = raw[1:]
    raw = [(n, r) for n, r in raw if any(r)]
    if not raw:
        return [], [], []
    headers = raw[0][1]
    while headers and not headers[-1]:
        headers = headers[:-1]
    width = max([len(headers)] + [len(r) for _, r in raw[1:]])
    headers = headers + [""] * (width - len(headers))
    return headers, [r + [""] * (width - len(r)) for _, r in raw[1:]], [n for n, _ in raw[1:]]


def _unmerged_rows(ws):
    """The sheet's rows, with a cell merged down several rows (a team name typed once for all its members)
    copied into every row it covers. Without this only the first of those rows has the value."""
    rows = [list(row) for row in ws.iter_rows(values_only=True)]
    for merged in ws.merged_cells.ranges:
        if merged.min_row == merged.max_row:
            continue  # merged across one row only (a title): keep it in its first cell, don't repeat it
        value = ws.cell(merged.min_row, merged.min_col).value
        for r in range(merged.min_row, merged.max_row + 1):
            for c in range(merged.min_col, merged.max_col + 1):
                if r - 1 < len(rows) and c - 1 < len(rows[r - 1]):
                    rows[r - 1][c - 1] = value
    return rows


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
    keys = [key.lower() for _, _, key in no_team if key]
    if not keys:
        return 0
    theirs = [Q(**{f"registration__person__{email}__in": keys}) for email in ("email", "kl_email", "contact_email")]
    return (TeamMember.objects.filter(team__event=event).annotate(student_id=Lower("registration__person__student_id"))
            .filter(Q(student_id__in=keys) | theirs[0] | theirs[1] | theirs[2]).count())


def _sheet_data(headers, rows, mapping):
    return [{key: (row[i] if i < len(row) else "") for key, i in mapping.items() if i is not None} for row in rows]


def team_preview(event, headers, rows, mapping, line_numbers, mode) -> dict:
    """What the import will do with teams, before anything is saved: a one-line summary and warnings (real row numbers)."""
    from .models import Team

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


def read(content, sheet_name="", header_row=0):
    headers, rows, _ = read_sheet(content, sheet_name, header_row)
    return headers, rows


def read_item(item):
    return read_sheet(item.content, item.sheet_name, item.header_row)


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


def normalized(headers, rows):
    """An in-memory workbook with just the header and data rows, for the import functions."""
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(headers)
    for row in rows:
        wb.active.append(row)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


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
        out.append({"index": i, "letter": get_column_letter(i + 1), "header": header, "samples": samples, "target": used.get(i)})
    return out


def auto_match(headers, targets_, saved=None) -> dict:
    """{target key: column index or None}: the saved mapping's header first, then by name."""
    keys = [_k(h) for h in headers]
    used, mapping = set(), {}
    for t in targets_:
        choice = None
        remembered = (saved or {}).get(t.key)
        if remembered and _k(remembered) in keys:
            choice = keys.index(_k(remembered))
        if choice is None:
            for alias in [_k(t.label)] + list(t.aliases):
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
            errors.append(f"Column {col_name(i, headers)} is matched to more than one field.")
    counts = Counter(_k(h) for h in headers if h)
    for name, n in counts.items():
        if n > 1:
            cols = ", ".join(get_column_letter(i + 1) for i, h in enumerate(headers) if _k(h) == name)
            warnings.append(f"Columns {cols} have the same header \"{name}\". Check which one is matched.")
    for i, h in enumerate(headers):
        if not h and any(i < len(r) and r[i] for r in rows):
            warnings.append(f"Column {get_column_letter(i + 1)} (column {i + 1}) has data but no header.")
    extra = [col_name(i, headers) for i, h in enumerate(headers) if h and i not in chosen]
    if extra:
        warnings.append("Not matched to any field, so ignored: " + "; ".join(extra) + ". Match them below to use them.")
    return errors, warnings


def row_checks(event, kind, headers, rows, mapping, targets_, want_new=False, options=None):
    """{sheet row: [problems]} before anything is saved: types, required values, choices, duplicates, clashes."""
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
            where = f"column {get_column_letter(i + 1)} ({headers[i] or t.label})"
            if t.defn is not None:
                _, error = clean_value(t.defn, raw)
                if error:
                    problems[line].append(f"Row {line}, {where}: {error}.")
            elif t.required and not raw:
                problems[line].append(f"Row {line}, {where}: required, but empty.")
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
    if want_new:
        return dict(problems), len(set(report.added))
    return dict(problems)


class _Rollback(Exception):
    pass


def _columns(mapping):
    return {i: key for key, i in mapping.items() if i is not None}


def replacing(kind, options) -> bool:
    from .bulk import REPLACE_KINDS

    return kind in REPLACE_KINDS and bool((options or {}).get("replace"))


def _run(event, kind, content_or_rows, mapping, only_rows, user, options=None, keys=None):
    """The import, and with "Replace the old list" the removal of old rows: teams before the import (the sheet makes
    them again), students and faculty after it (those not in the sheet)."""
    from . import bulk

    if not replacing(kind, options) or keys is None:
        return _import(event, kind, content_or_rows, mapping, only_rows, user, options)
    if kind == "teams":
        plan = bulk.apply_replace(event, kind, keys, by=user)
        report = _import(event, kind, content_or_rows, mapping, only_rows, user, options)
    else:
        report = _import(event, kind, content_or_rows, mapping, only_rows, user, options)
        plan = bulk.apply_replace(event, kind, keys, by=user)
    report.removed = [bulk._label(r) for r in plan.remove]
    report.kept = [f"{bulk._label(r)}: {why}" for r, why in plan.keep]
    return report


def _import(event, kind, content_or_rows, mapping, only_rows, user, options=None):
    upload = content_or_rows
    columns = _columns(mapping)
    if kind == "students":
        return services.import_students(event, upload, by=user, columns=columns, only_rows=only_rows,
                                        team_mode=team_mode(mapping, options))
    if kind == "faculty":
        return services.import_faculty(event, upload, by=user, columns=columns, only_rows=only_rows)
    if kind == "people":
        return services.import_people(event, upload, by=user, columns=columns, only_rows=only_rows)
    if kind == "rooms":
        return services.import_rooms(event, upload, columns=columns, only_rows=only_rows)
    if kind == "teams":
        return services.import_teams(event, upload, by=user, columns=columns, only_rows=only_rows)
    return services.import_allocations(event, upload, columns=columns, only_rows=only_rows)


def _dry_run(event, kind, mapping, rows, headers, skip, options=None):
    """Run the import inside a transaction that is always rolled back, to collect its row problems."""
    from .bulk import sheet_keys

    keys = sheet_keys(kind, headers, rows, mapping) if replacing(kind, options) else None
    buffer = normalized(headers, rows)
    only = {line for line in range(2, len(rows) + 2) if line not in skip}
    result = services.ImportReport()
    try:
        with transaction.atomic():
            buffer.seek(0)
            result = _run(event, kind, buffer, mapping, only, None, options, keys)
            raise _Rollback
    except _Rollback:
        pass
    return result


def run_import(upload, mapping, only_rows, user):
    headers, rows, _ = read_item(upload)
    headers, rows, mapping = with_constants(headers, rows, mapping, upload.constants)
    from .bulk import sheet_keys

    keys = sheet_keys(upload.kind, headers, rows, mapping) if replacing(upload.kind, upload.options) else None
    return _run(upload.event, upload.kind, normalized(headers, rows), mapping, only_rows, user, upload.options, keys)


def remember(event, kind, headers, mapping):
    from .models import ImportMapping

    saved = {key: headers[i] for key, i in mapping.items() if i is not None and i < len(headers)}
    ImportMapping.objects.update_or_create(event=event, kind=kind, defaults={"mapping": saved})


def saved_mapping(event, kind) -> dict:
    from .models import ImportMapping

    row = ImportMapping.objects.filter(event=event, kind=kind).first()
    return row.mapping if row else {}


def skipped_workbook(upload) -> bytes:
    from openpyxl import Workbook

    headers, rows, numbers = read_item(upload)
    by_row = dict(zip(numbers, rows))
    skipped = upload.result.get("skipped", {})
    wb = Workbook()
    ws = wb.active
    ws.title = "Skipped rows"
    ws.append(["Sheet row", "Why it was skipped"] + headers)
    for line, reasons in sorted(skipped.items(), key=lambda kv: int(kv[0])):
        ws.append([int(line), " ".join(reasons)] + by_row.get(int(line), []))
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()

