"""Excel imports, room allocation and marks for hackathons.

The Excel layouts are not fixed yet, so every import matches columns by header
name (with common spellings), keeps columns it doesn't know as extra data, and
reports problems row by row instead of failing the whole file.
"""

import datetime
import re
from collections import defaultdict
from dataclasses import dataclass, field

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.text import get_text_list
from openpyxl import load_workbook

from access.models import EventJob
from access.parts import PARTS, jobs_at
from access.rules import is_admin
from access.selectors import own_password_only
from access.services import give_job
from people.finder import Found, clean_id, find, find_or_create, find_typed
from people.models import normalise_email
from people.services import issue_temp_password, make_faculty
from registrations.answers import read_answer
from registrations.models import Registration
from registrations.services import RegistrationError, add_person
from teams.services import TeamError, drop_if_empty, find_team, join, leave, membership_of, named_after, new_team

from .models import (
    STAR_SCALE, Assignment, Room, Round, Score, Team, TeamMember, clean_team_name, clean_team_number, member_conflict, room_conflict,
)

# --- Reading Excel ------------------------------------------------------------

PERSON_COLUMNS = {
    "name": ["name", "full name", "student name", "participant name", "faculty name", "name of the faculty", "faculty", "judge", "judge name"],
    "email": ["email", "email id", "e mail", "mail", "mail id", "email address", "student email", "faculty email", "official email", "kl email"],
    "phone": ["phone", "mobile", "contact", "phone number", "mobile number", "contact number", "contact no", "mobile no", "phone no", "whatsapp"],
    "student_id": ["kl id", "student id", "id number", "university id", "roll no", "roll number", "registration number", "reg no", "regd no"],
    "employee_id": ["employee id", "emp id", "empid", "emp no", "employee no", "employee number", "faculty id", "staff id", "id no"],
    "designation": ["designation", "post", "position", "title of the post"],
    "branch": ["branch", "department", "dept", "school", "programme", "program"],
    "year": ["year", "year of study", "study year"],
    "institution": ["institution", "college", "university", "institute"],
}
STUDENT_COLUMNS = {
    **{k: PERSON_COLUMNS[k] for k in ("name", "email", "phone", "branch", "year", "institution")},
    "student_id": PERSON_COLUMNS["student_id"] + ["id", "kl id number", "student kl id"],
    "team": ["team", "team name", "group", "group name", "name of the team", "name of team"],
    "team_number": ["team no", "team number", "team #", "team id", "group no", "team num", "team sno", "group number"],
    "project_title": ["project", "project title", "project name", "title", "idea", "title of the project", "title of project"],
    "project_description": ["project description", "description", "problem statement", "problem", "abstract", "idea description"],
    "category": ["category", "theme", "domain", "project category"],
    "room": ["room", "room no", "room number", "lab", "venue", "allocated room"],
    "mentor": ["mentor", "mentor name", "mentor email", "guide", "faculty mentor"],
}
FACULTY_COLUMNS = {k: PERSON_COLUMNS[k] for k in ("name", "email", "phone", "employee_id", "branch", "student_id", "designation")}
ALLOCATION_COLUMNS = {
    "round": ["round", "round name", "round no", "round number"],
    "faculty": ["faculty", "faculty email", "faculty employee id", "employee id", "emp id", "faculty id", "login id", "faculty login id", "faculty name", "judge", "jury", "evaluator", "email"],
    "room": ["room", "room no", "room number", "lab", "venue"],
    "team": ["team", "team name", "group"],
    "member": ["member", "member email", "student email", "student", "kl id", "student kl id", "roll no"],
}
ROOM_COLUMNS = {
    "name": ["room", "room code", "room no", "room number", "room name", "lab"],
    "capacity": ["max teams", "capacity", "teams", "max", "maximum teams", "no of teams"],
    "block": ["block", "building"],
    "floor": ["floor", "floor no"],
    "notes": ["notes", "note", "remarks", "description"],
}


def _key(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        value = value.date() if value.time() == datetime.time() else value
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def read_rows(upload):
    """The first sheet as (headers, rows), skipping blank rows. Raises ImportFileError if unreadable."""
    try:
        wb = load_workbook(upload, read_only=True, data_only=True)
    except Exception as exc:  # a damaged or non-Excel file
        raise ImportFileError("That file could not be read as Excel (.xlsx).") from exc
    ws = wb.worksheets[0]
    rows = [[_cell(v) for v in row] for row in ws.iter_rows(values_only=True)]
    rows = [r for r in rows if any(r)]
    if not rows:
        return [], []
    return rows[0], rows[1:]


def match_columns(headers, spec, also=None):
    """{column index: field} for headers we know, by exact alias; first match wins."""
    lookup = {}
    for name, aliases in spec.items():
        for alias in aliases:
            lookup.setdefault(alias, name)
    for alias, name in (also or {}).items():
        lookup.setdefault(_key(alias), name)
    columns = {}
    for i, header in enumerate(headers):
        name = lookup.get(_key(header))
        if name and name not in columns.values():
            columns[i] = name
    return columns


def _row_data(headers, row, columns):
    data = {name: (row[i] if i < len(row) else "") for i, name in columns.items()}
    extra = {headers[i]: v for i, v in enumerate(row) if i not in columns and i < len(headers) and headers[i] and v}
    return data, extra


class ImportFileError(Exception):
    pass


@dataclass
class ImportReport:
    created: int = 0
    updated: int = 0
    problems: list[str] = field(default_factory=list)  # rows (or parts) skipped
    warnings: list[str] = field(default_factory=list)  # done, but someone should look
    added: list[int] = field(default_factory=list)  # registrations new to the event (for the "you've been added" email)
    removed: list[str] = field(default_factory=list)  # "Replace the old list": who or what was removed
    kept: list[str] = field(default_factory=list)  # ... and what was kept, with why

    def summary(self, noun: str) -> str:
        text = f"{self.created} {noun} added, {self.updated} updated."
        if self.problems:
            text += f" {len(self.problems)} problem(s)."
        if self.warnings:
            text += f" {len(self.warnings)} warning(s)."
        return text


# --- People -------------------------------------------------------------------


def who_in_row(data) -> dict:
    """What a row of a sheet says about someone, as find_or_create() takes it."""
    return {
        **{key: data.get(key) for key in ("name", "student_id", "employee_id", "email", "phone")},
        "branch": data.get("branch") or "", "year_of_study": data.get("year") or "", "institution": data.get("institution") or "",
        "designation": " ".join((data.get("designation") or "").split()),
    }


def person_from_row(data) -> Found:
    """The person in a row, found or added. Blanks are filled in; nothing they already have is overwritten."""
    return find_or_create(**who_in_row(data))


def save_custom_values(event, person, data, applies_to):
    """Custom detail fields (data keys "f:<key>") into PersonDetails, checked against their definitions."""
    from .fields import clean_value
    from .models import FieldDefinition, PersonDetails

    given = {k[2:]: v for k, v in data.items() if k.startswith("f:")}
    if not given or not applies_to:
        return
    defs = {d.key: d for d in FieldDefinition.objects.filter(event=event, applies_to=applies_to, builtin="")}
    details, _ = PersonDetails.objects.get_or_create(event=event, person=person)
    for key, raw in given.items():
        if key in defs and raw not in ("", None):
            value, error = clean_value(defs[key], raw)
            if not error:
                details.values[key] = value
    details.save()


@transaction.atomic
def import_faculty(event, upload, by=None, columns=None, only_rows=None) -> ImportReport:
    """Judges, one row per person: accounts are matched or made, and each gets the judge's job at this event.

    columns ({column index: field}) comes from the import's matching screen; without it, headers are matched by name.
    only_rows limits the import to those sheet rows (the ones that passed the row check).
    """
    report = ImportReport()
    headers, rows = read_rows(upload)
    columns = columns if columns is not None else match_columns(headers, FACULTY_COLUMNS)
    if "name" not in columns.values():
        report.problems.append("No Name column in the first row of the first sheet.")
        return report
    for line, row in enumerate(rows, start=2):
        if only_rows is not None and line not in only_rows:
            continue
        data, extra = _row_data(headers, row, columns)
        with transaction.atomic():
            found = person_from_row(data)
            if found.problem:
                report.problems.append(f"Row {line}: {found.problem}.")
                continue
            save_custom_values(event, found.person, data, "faculty")
            _, created = give_job(event, found.person, EventJob.Job.JUDGE, extra=extra, by=by)
        report.created += created
        report.updated += not created
    return report


def issue_credentials(event, expires_at, which="new", *, by):
    """Temporary passwords for this event's judges and mentors and, when an admin asks, its organisers and volunteers.

    Returns [(person, jobs, password)]. People whose password only they may change are left out.
    """
    names = {EventJob.Job.JUDGE: "Faculty", EventJob.Job.MENTOR: "Mentor"}
    if is_admin(by):
        names |= {EventJob.Job.ORGANISER: "Organiser", EventJob.Job.VOLUNTEER: "Volunteer"}
    jobs = list(event.jobs.active().filter(job__in=names).select_related("person"))
    left_out = own_password_only([row.person for row in jobs], by)
    people = {}
    for row in sorted(jobs, key=lambda row: list(names).index(row.job)):
        if row.person_id not in left_out:
            people.setdefault(row.person_id, (row.person, []))[1].append(names[row.job])
    issued = []
    with transaction.atomic():
        for person, roles in sorted(people.values(), key=lambda pr: pr[0].display_name):
            if which == "new" and person.has_usable_password():
                continue
            issued.append((person, ", ".join(roles), issue_temp_password(person, expires_at)))
    return issued


# --- Students and teams -------------------------------------------------------


def _find_faculty(jobs, text) -> EventJob | None:
    """The one of these jobs whose person this text names: their email, employee ID, login ID or name."""
    text = (text or "").strip()
    if not text:
        return None
    jobs = jobs.select_related("person")
    person = find_typed(text)
    return (jobs.filter(person=person).first() if person else None) or jobs.filter(person__full_name__iexact=text).first()


@transaction.atomic
def set_mentor(team, person, name="", *, by=None) -> None:
    """Who mentors this team from now on: this person, who gets the mentor's job here with it. Without a person, only this
    name, which may be empty. Whoever mentored the team before keeps the job."""
    team.mentor, team.mentor_name = person, "" if person else name
    team.save(update_fields=["mentor", "mentor_name"])
    if person:
        give_job(team.event, person, EventJob.Job.MENTOR, by=by)


@transaction.atomic
def claim_teams(job) -> list[Team]:
    """A new mentor gets the teams that already named them: a list of students can come before the list of mentors, and
    then a team's mentor is only a name, an email or an employee ID that was in the sheet."""
    person = job.person
    called = {_key(text) for text in (person.full_name, person.email, person.contact_email, person.employee_id)} - {""}
    teams = [team for team in job.event.teams.filter(mentor=None).exclude(mentor_name="") if _key(team.mentor_name) in called]
    for team in teams:
        set_mentor(team, person)
    return teams


def get_room(event, name) -> Room | None:
    from .models import clean_room_code, parse_room_code

    name = clean_room_code(name) if parse_room_code(name) else " ".join((name or "").split())
    if not name:
        return None
    return Room.objects.filter(event=event, name__iexact=name).first() or Room.objects.create(event=event, name=name)


def room_change_warnings(team, new_room) -> list[str]:
    """What a move to new_room would break: faculty who would then judge teams in two rooms in one round."""
    if team.pk is None or (new_room and new_room.pk) == team.room_id:
        return []
    out = []
    for a in team.assignments.select_related("faculty__person", "round"):
        clash = (
            Assignment.objects.filter(round=a.round, faculty=a.faculty)
            .exclude(team=team)
            .exclude(team__room=new_room)
            .exists()
        )
        if clash:
            out.append(
                f"{a.faculty} judges {team.name} in {a.round}, and also teams in other rooms; after this move they "
                f"would judge in two rooms. Change the allocation too."
            )
    return out


def set_team_room(team, room) -> list[str]:
    warnings = room_change_warnings(team, room)
    team.room = room
    team.save(update_fields=["room"])
    return warnings


# How the students import forms teams (chosen on the column step).
TEAM_MODES = {
    "name": "Team name",
    "number": "Team number",
    "number_named": "Team number, named from the team-name column where one is given",
}
TEAM_VALUE_FIELDS = (("project_title", "project title"), ("project_description", "project description"), ("category", "category"))


def team_mode_for(used, chosen="") -> str:
    """The team mode to use: the one chosen, else (c) when both a number and a name column are used, else by what's used."""
    used = set(used)
    if chosen in TEAM_MODES:
        return chosen
    if "team_number" in used:
        return "number_named" if "team" in used else "number"
    return "name"


def team_column_for(mode) -> str:
    """The column that decides who is in which team for this mode."""
    return "team" if mode == "name" else "team_number"


@dataclass
class TeamGroup:
    key: str
    number: str = ""
    name: str = ""  # from the sheet; "" when no row of the team has one (numbered teams are then called "Team <number>")
    lines: list = field(default_factory=list)
    values: dict = field(default_factory=dict)  # project title, description and category: the first non-blank value

    @property
    def label(self) -> str:
        return f"team number {self.number}" if self.number else f"team \"{self.name}\""


@dataclass
class TeamPlan:
    mode: str
    groups: dict = field(default_factory=dict)  # key -> TeamGroup, in sheet order
    row_key: dict = field(default_factory=dict)  # sheet line -> group key (lines without a team are not here)
    no_team: list = field(default_factory=list)  # sheet lines with no team number (or, by name, no team name)
    errors: dict = field(default_factory=dict)  # sheet line -> [problems]
    warnings: list = field(default_factory=list)


def plan_teams(rows, mode) -> TeamPlan:
    """Group sheet rows into teams before anything is saved. rows: [(sheet line, row data)].

    By name (a), rows with the same team name (ignoring case and spaces) form a team. By number (b, c), rows with the
    same team number form a team; with (c) the team takes the name any of its rows gives. Two different names for one
    number is an error on every row of that number. A name that is just a member's name or KL ID is never used.
    """
    plan = TeamPlan(mode=mode)
    names = defaultdict(dict)  # key -> {name key: (name, first line)}
    people = defaultdict(set)  # key -> members' names and KL IDs, lower case
    seen_values = defaultdict(lambda: defaultdict(dict))  # key -> field -> {value: first line}
    for line, data in rows:
        name = clean_team_name(data.get("team")) if mode != "number" else ""
        number = clean_team_number(data.get("team_number")) if mode != "name" else ""
        key = (name.lower() if mode == "name" else number)
        if not key:
            plan.no_team.append(line)
            continue
        group = plan.groups.setdefault(key, TeamGroup(key=key, number=number, name=name if mode == "name" else ""))
        group.lines.append(line)
        plan.row_key[line] = key
        people[key] |= {v.lower() for v in (" ".join(str(data.get("name") or "").split()), clean_id(data.get("student_id"))) if v}
        if mode == "number_named" and name:
            names[key].setdefault(name.lower(), (name, line))
        for fname, _ in TEAM_VALUE_FIELDS:
            value = " ".join(str(data.get(fname) or "").split()) if fname != "project_description" else str(data.get(fname) or "").strip()
            if value:
                seen_values[key][fname].setdefault(value, line)
                group.values.setdefault(fname, value)
    for key, group in plan.groups.items():
        found = list(names[key].values())
        if mode == "name" and group.name.lower() in people[key]:
            plan.warnings.append(f"Row {group.lines[0]}: the team name \"{group.name}\" is a student's own name or KL ID. "
                                 "Check the team column.")
        usable = [(n, line) for n, line in found if n.lower() not in people[key]]
        for n, line in found:
            if n.lower() in people[key]:
                plan.warnings.append(f"Row {line}: \"{n}\" is a student's own name or KL ID, so it isn't used as the name of "
                                     f"team number {group.number}.")
        if len(usable) > 1:
            listed = " and ".join(f"\"{n}\" (row {line})" for n, line in usable)
            for line in group.lines:
                plan.errors.setdefault(line, []).append(
                    f"Row {line}: team number {group.number} has different team names: {listed}. Use one name for the whole team.")
        elif usable:
            group.name = usable[0][0]
        for fname, label in TEAM_VALUE_FIELDS:
            options = seen_values[key][fname]
            if len(options) > 1:
                first = next(iter(options.values()))
                rows_text = ", ".join(str(line) for line in sorted(options.values()))
                plan.warnings.append(f"The rows of {group.label} (rows {rows_text}) give different {label}s; "
                                     f"the one in row {first} is used.")
    return plan


def _team_for_group(event, group, mode, cache, report_warnings) -> tuple[Team | None, str]:
    """(team, problem): the team a planned group goes into, made if needed. Same answer for every row of the group."""
    if group.key in cache:
        return cache[group.key]
    if mode == "name":
        result = (find_team(event, group.name) or Team.objects.create(event=event, name=group.name), "")
        cache[group.key] = result
        return result
    team = Team.objects.filter(event=event, number=group.number).first()
    problem = ""
    if team is not None:
        if group.name and clean_team_name(group.name).lower() != team.name.lower():
            clash = find_team(event, group.name)
            if clash and clash.pk != team.pk:
                problem = (f"team number {group.number} is called \"{group.name}\" in the sheet, but another team already has "
                           "that name. Change one of them.")
            else:
                report_warnings.append(f"Team number {group.number} was renamed from \"{team.name}\" to \"{group.name}\".")
                team.name = group.name
                team.save(update_fields=["name"])
    else:
        name = group.name or f"Team {group.number}"
        existing = find_team(event, name)
        if existing is not None and group.name and not existing.number:
            existing.number = group.number  # the same team, made earlier by name: it gets its number
            existing.save(update_fields=["number"])
            team = existing
        elif existing is not None:
            other = f" (team number {existing.number})" if existing.number else ""
            problem = (f"team number {group.number} would be called \"{name}\", but another team{other} already has that name. "
                       "Rename that team, or give this one a name in the sheet.")
        else:
            try:
                with transaction.atomic():
                    team = Team.objects.create(event=event, name=name, number=group.number)
            except IntegrityError:
                problem = f"team number {group.number} or the name \"{name}\" is already used by another team."
    result = (None, problem) if problem else (team, "")
    cache[group.key] = result
    return result


def student_columns_missing(event, used) -> str:
    """What a sheet of the people who take part still needs, or "" when it has it."""
    if event.needs_kl_ids and not {"name", "student_id"} <= used:
        return "The first row needs a Name and a KL ID column: each student is matched by their KL ID."
    if "name" not in used or not {"student_id", "email"} & used:
        return "The first row needs a Name column and a KL ID or Email column: people are matched by their KL ID, or by their email."
    return ""


def _student_row_problem(event, data, line, seen) -> str:
    """Why a row of that sheet can't be used, or "". seen: the row of everyone so far, by their KL ID or their email."""
    student_id, email = clean_id(data.get("student_id")), normalise_email(data.get("email")) or ""
    if event.needs_kl_ids and not student_id:
        return "no KL ID."
    if not (student_id or email):
        return "no KL ID and no email."
    if not " ".join((data.get("name") or "").split()):
        return "no name."
    key = (student_id or email).lower()
    if key in seen:
        return f"{f'KL ID {student_id}' if student_id else email} is also in row {seen[key]}."
    seen[key] = line
    return ""


def _answers_in_row(questions, data) -> tuple[dict, list[str]]:
    """The answers to the questions at sign-up that a row holds, and what is wrong with the cells that hold none."""
    answers, unread = {}, []
    for question in questions:
        cell = data.get(f"q:{question.key}")
        answer, problem = read_answer(question, cell)
        if answer:
            answers[question.key] = answer
        elif problem:
            unread.append(f"\"{cell}\" was left out as the answer to \"{question.label}\": {problem}.")
    return answers, unread


def _go_to_team(registration, team, mode, line, report, extra) -> None:
    """Put someone in the team that their row gives them, or in none, and say which team they left for it."""
    person, member = registration.person, membership_of(registration)
    if team is None:
        left = leave(registration)
        if left:
            report.warnings.append(f"Row {line}: {person.display_name} has no {'team name' if mode == 'name' else 'team number'}, "
                                   f"so they were taken out of {left.name} and are listed under Not in a team.")
    else:
        # By number, the first row of a team is its leader. By name, the sheet of a hackathon doesn't say who leads.
        may_lead = mode != "name" or not team.event.is_hackathon or bool(member and member.is_leader)
        left = join(registration, team, may_lead=may_lead, extra=extra)
        if left:
            report.warnings.append(f"Row {line}: {person.display_name} moved from {left.name} to {team.name}.")
    if left and named_after(left, person) and drop_if_empty(left):
        report.warnings.append(f"Row {line}: removed the empty team \"{left.name}\" that was made for {person.display_name} alone.")


def _fill_in_team(team, values, data, line, report, by) -> None:
    """What a row says about its team: the project, the category, the mentor and the room."""
    event = team.event
    changed = [name for name, _ in TEAM_VALUE_FIELDS if values.get(name) and getattr(team, name) != values[name]]
    for name in changed:
        setattr(team, name, values[name])
    if data.get("mentor"):
        mentor = _find_faculty(event.jobs.faculty(), data["mentor"])
        if mentor and team.mentor_id != mentor.person_id:
            set_mentor(team, mentor.person, by=by)
            if team.assignments.filter(faculty__person=mentor.person).exists():
                report.warnings.append(f"Row {line}: {mentor} now mentors {team.name} but is also allocated to judge it. Remove that allocation.")
        elif not mentor and team.mentor_name != data["mentor"] and not team.mentor_id:
            set_mentor(team, None, data["mentor"])
    if changed:
        team.save(update_fields=changed)
    if data.get("room"):
        room = get_room(event, data["room"])
        if team.room_id != room.pk:
            report.warnings += [f"Row {line}: {warning}" for warning in set_team_room(team, room)]


@transaction.atomic
def import_students(event, upload, by=None, columns=None, only_rows=None, team_mode="") -> ImportReport:
    """Everyone who takes part, one row per person, with their teams, rooms and mentors.

    A row needs a name and what tells people apart: the KL ID, or, where people from other colleges take part, an email
    (Event.needs_kl_ids). Whoever is on the list already is updated. Teams are formed by team name, or by team number (see
    plan_teams and TEAM_MODES). When the sheet has the column that forms teams, a blank value means "not in a team":
    someone in a team is taken out of it, and no team is ever made up for them. Without that column, everyone stays where
    they are. columns and only_rows come from the import's matching screen (see import_faculty).
    """
    report = ImportReport()
    headers, rows = read_rows(upload)
    questions = list(event.questions.all())
    if columns is None:
        columns = match_columns(headers, STUDENT_COLUMNS, {name: f"q:{q.key}" for q in questions for name in (q.key, q.label)})
    used = set(columns.values())
    if missing := student_columns_missing(event, used):
        report.problems.append(missing)
        return report
    mode = team_mode_for(used, team_mode)
    forms_teams = team_column_for(mode) in used
    plan = plan_teams([(line, _row_data(headers, row, columns)[0]) for line, row in enumerate(rows, start=2)], mode)
    report.warnings += plan.warnings
    teams_cache, seen = {}, {}
    for line, row in enumerate(rows, start=2):
        if only_rows is not None and line not in only_rows:
            continue
        data, extra = _row_data(headers, row, columns)
        if problem := _student_row_problem(event, data, line, seen):
            report.problems.append(f"Row {line}: {problem}")
            continue
        if forms_teams and line in plan.errors:
            report.problems += plan.errors[line]
            continue
        group = plan.groups.get(plan.row_key.get(line)) if forms_teams else None
        answers, unread = _answers_in_row(questions, data)
        report.warnings += [f"Row {line}: {problem}" for problem in unread]
        with transaction.atomic():
            team, problem = _team_for_group(event, group, mode, teams_cache, report.warnings) if group else (None, "")
            if problem:
                report.problems.append(f"Row {line}: {problem}")
                continue
            try:
                added = add_person(event, {**who_in_row(data), "id_first": True}, source=Registration.Source.IMPORT, by=by, answers=answers)
            except RegistrationError as exc:
                report.problems.append(f"Row {line}: {exc}")
                continue
            registration = added.registration
            save_custom_values(event, registration.person, data, "student")
            if added.new_here:
                report.created += 1
                report.added.append(registration.pk)
            else:
                report.updated += 1
            if not forms_teams:
                member = membership_of(registration)
                team = member.team if member else None
            _go_to_team(registration, team, mode, line, report, extra)
            if team:
                values = group.values if group else {name: data.get(name) for name, _ in TEAM_VALUE_FIELDS}
                _fill_in_team(team, values, data, line, report, by)
    return report


# --- Allocation ---------------------------------------------------------------


class AllocationError(Exception):
    pass


@transaction.atomic
def allocate_room(round_, faculty, room) -> tuple[int, list[str]]:
    """Website allocation: this faculty member judges every team in this room in this round.

    One faculty member judges one room per round. Teams they mentor are skipped.
    Returns (new allocations, notes).
    """
    if round_.event_id != faculty.event_id or round_.event_id != room.event_id:
        raise AllocationError("The round, faculty member and room must belong to the same event.")
    other = (
        Assignment.objects.filter(round=round_, faculty=faculty).exclude(team__room=room).select_related("team__room").first()
    )
    if other:
        where = other.team.room.name if other.team.room else "a team with no room"
        raise AllocationError(
            f"{faculty} already judges in {where} in {round_}. One faculty member judges one room per round; "
            f"remove that allocation first."
        )
    from .rubric import eligible_team_ids

    made, notes = 0, []
    ids = eligible_team_ids(round_)
    for team in room.teams.all():
        if ids is not None and team.pk not in ids:
            notes.append(f"Skipped {team.name}: it did not advance to {round_.name}.")
            continue
        if team.mentor_id == faculty.person_id:
            notes.append(f"Skipped {team.name}: {faculty} mentors it.")
            continue
        if member_conflict(faculty.person_id, team):
            notes.append(f"Skipped {team.name}: {faculty} is one of its members.")
            continue
        assignment = Assignment(round=round_, faculty=faculty, team=team, source=Assignment.Source.WEBSITE)
        if Assignment.objects.filter(round=round_, faculty=faculty, team=team).exists():
            continue
        assignment.full_clean()
        assignment.save()
        made += 1
    if not room.teams.exists():
        notes.append(f"{room.name} has no teams yet. Allocate again after adding them.")
    return made, notes


@transaction.atomic
def allocate_teams(round_, faculty_list, teams) -> tuple[int, list[str]]:
    """Website allocation of a jury panel: every chosen faculty member judges every chosen team in this round.

    The teams must all be in one room (one faculty member judges one room per round). Teams a faculty member mentors,
    belongs to or takes attendance for are skipped for them, with a note. All or nothing when a rule is broken.
    """
    from .models import volunteer_conflict
    from .rubric import eligible_team_ids

    faculty_list, teams = list(faculty_list), list(teams)
    if not faculty_list or not teams:
        raise AllocationError("Tick at least one faculty member and at least one team.")
    if any(x.event_id != round_.event_id for x in [*faculty_list, *teams]):
        raise AllocationError("The round, faculty and teams must belong to the same event.")
    rooms = {t.room_id for t in teams}
    if len(rooms) > 1:
        names = ", ".join(sorted({t.room.name if t.room else "no room" for t in teams}))
        raise AllocationError(f"Pick teams from one room: one faculty member judges one room per round. You picked teams in {names}.")
    room_id = rooms.pop()
    for faculty in faculty_list:
        elsewhere = Assignment.objects.filter(round=round_, faculty=faculty).exclude(
            Q(team__room__isnull=True) if room_id is None else Q(team__room_id=room_id)).select_related("team__room").first()
        if elsewhere:
            where = elsewhere.team.room.name if elsewhere.team.room else "a team with no room"
            raise AllocationError(f"{faculty} already judges in {where} in {round_}. One faculty member judges one room per round; "
                                  "remove that allocation first, or pick teams in that room.")
    ids = eligible_team_ids(round_)
    made, notes = 0, []
    for team in teams:
        if ids is not None and team.pk not in ids:
            notes.append(f"Skipped {team.name}: it did not advance to {round_.name}.")
            continue
        for faculty in faculty_list:
            if team.mentor_id == faculty.person_id:
                notes.append(f"Skipped {team.name} for {faculty}: they mentor it.")
                continue
            why = member_conflict(faculty.person_id, team) or volunteer_conflict(faculty.person_id, team)
            if why:
                notes.append(f"Skipped {team.name} for {faculty}: {why}")
                continue
            if Assignment.objects.filter(round=round_, faculty=faculty, team=team).exists():
                continue
            assignment = Assignment(round=round_, faculty=faculty, team=team, source=Assignment.Source.WEBSITE)
            assignment.full_clean()
            assignment.save()
            made += 1
    return made, notes


@transaction.atomic
def unallocate_room(round_, faculty, room) -> tuple[int, int]:
    """Remove this faculty member from this room in this round. Allocations that already have marks stay."""
    qs = Assignment.objects.filter(round=round_, faculty=faculty, team__room=room)
    kept = qs.filter(scores__isnull=False).distinct().count()
    removed, _ = qs.filter(scores__isnull=True).delete()
    return removed, kept


def room_rule_warnings(event) -> list[str]:
    """Faculty who judge teams in more than one room in one round (possible through imports or room moves)."""
    rooms = defaultdict(set)
    for round_name, faculty_name, room_name in Assignment.objects.filter(round__event=event).values_list(
        "round__name", "faculty__person__full_name", "team__room__name"
    ):
        rooms[(round_name, faculty_name)].add(room_name or "no room")
    return [
        f"{faculty} judges in {len(r)} rooms in {round_name}: {', '.join(sorted(r))}."
        for (round_name, faculty), r in sorted(rooms.items())
        if len(r) > 1
    ]


def mentor_conflicts(event) -> list[str]:
    """Allocations where the judge mentors the team (possible if the mentor was set after allocating)."""
    return [
        f"{a.faculty} mentors {a.team.name} but is allocated to judge it in {a.round}."
        for a in Assignment.objects.filter(round__event=event, team__mentor=F("faculty__person")).select_related(
            "faculty__person", "team", "round"
        )
    ]


def _find_round(event, text):
    text = (text or "").strip()
    qs = Round.objects.filter(event=event)
    if not text:
        return qs.first() if qs.count() == 1 else None
    found = qs.filter(name__iexact=text).first()
    if found:
        return found
    digits = re.sub(r"\D", "", text)
    return qs.filter(position=int(digits)).first() if digits else None


def find_member_registration(event, text):
    """The confirmed registration of the student with this email or KL ID."""
    person = find_typed(text)
    return Registration.objects.filter(event=event, status=Registration.Status.CONFIRMED, person=person).first() if person else None


@transaction.atomic
def import_rooms(event, upload, columns=None, only_rows=None) -> ImportReport:
    """Rooms to use, with their max teams. Codes like R206 give the block and floor unless the file says otherwise."""
    report = ImportReport()
    headers, rows = read_rows(upload)
    columns = columns if columns is not None else match_columns(headers, ROOM_COLUMNS)
    if "name" not in columns.values():
        report.problems.append("The first row needs a Room column.")
        return report
    for line, row in enumerate(rows, start=2):
        if only_rows is not None and line not in only_rows:
            continue
        data, _ = _row_data(headers, row, columns)
        from .models import clean_room_code, parse_room_code

        name = clean_room_code(data.get("name"))
        if not name:
            report.problems.append(f"Row {line}: no room number.")
            continue
        if not parse_room_code(name):
            report.problems.append(f"Row {line}: \"{data.get('name')}\" isn't a room number like L502.")
            continue
        capacity = data.get("capacity") or ""
        if capacity and not capacity.isdigit():
            report.problems.append(f"Row {line}: max teams \"{capacity}\" is not a whole number.")
            continue
        room = Room.objects.filter(event=event, name__iexact=name).first()
        created = room is None
        room = room or Room(event=event, name=name)
        if capacity:
            room.capacity = int(capacity)
        room.save()  # block and floor come from the number
        report.created += created
        report.updated += not created
    return report


@transaction.atomic
def import_allocations(event, upload, columns=None, only_rows=None) -> ImportReport:
    """Rows of (round, faculty, room or team). Breaking the one-room rule is allowed but warned; mentors never judge their team."""
    report = ImportReport()
    headers, rows = read_rows(upload)
    columns = columns if columns is not None else match_columns(headers, ALLOCATION_COLUMNS)
    names = set(columns.values())
    if "faculty" not in names or not ({"room", "team", "member"} & names):
        report.problems.append("The first row needs a Faculty column (email, employee ID, login ID or name) and a Team, team member or Room column.")
        return report
    for line, row in enumerate(rows, start=2):
        if only_rows is not None and line not in only_rows:
            continue
        data, _ = _row_data(headers, row, columns)
        round_ = _find_round(event, data.get("round"))
        if not round_:
            report.problems.append(f"Row {line}: no round matches \"{data.get('round', '')}\". Add the rounds first.")
            continue
        faculty = _find_faculty(event.jobs.judges(), data.get("faculty"))
        if not faculty:
            report.problems.append(f"Row {line}: no faculty member of this event matches \"{data.get('faculty', '')}\".")
            continue
        if not data.get("team") and data.get("member"):
            registration = find_member_registration(event, data["member"])
            membership = TeamMember.objects.filter(registration=registration).select_related("team").first() if registration else None
            if not membership:
                report.problems.append(f"Row {line}: no student in a team matches \"{data['member']}\".")
                continue
            data["team"] = membership.team.name
        if data.get("team"):
            teams = list(Team.objects.filter(event=event, name__iexact=data["team"]))
            if not teams:
                report.problems.append(f"Row {line}: no team called \"{data['team']}\".")
                continue
        else:
            room = Room.objects.filter(event=event, name__iexact=data.get("room", "")).first()
            if not room:
                report.problems.append(f"Row {line}: no room called \"{data.get('room', '')}\".")
                continue
            teams = list(room.teams.all())
        from .rubric import eligible_team_ids

        ids = eligible_team_ids(round_)
        for team in teams:
            if ids is not None and team.pk not in ids:
                report.problems.append(f"Row {line}: {team.name} did not advance to {round_.name}. Not allocated.")
                continue
            if team.mentor_id == faculty.person_id:
                report.problems.append(f"Row {line}: {faculty} mentors {team.name}, so they can't judge it. Not allocated.")
                continue
            if member_conflict(faculty.person_id, team):
                report.problems.append(f"Row {line}: {faculty} is a member of {team.name}, so they can't judge it. Not allocated.")
                continue
            if Assignment.objects.filter(round=round_, faculty=faculty, team=team).exists():
                continue
            clash = room_conflict(round_.pk, faculty.pk, team)
            if clash:
                report.warnings.append(f"Row {line}: {faculty}, {team.name}: {clash}")
            from .models import volunteer_conflict

            clash = volunteer_conflict(faculty.person_id, team)
            if clash:
                report.problems.append(f"Row {line}: {faculty}, {team.name}: {clash}")
                continue
            Assignment.objects.create(round=round_, faculty=faculty, team=team, source=Assignment.Source.IMPORT)
            report.created += 1
    return report


# --- Rounds and marks ---------------------------------------------------------


def open_round_now(round_):
    now = timezone.now()
    round_.opens_at = now
    if round_.closes_at and round_.closes_at <= now:
        round_.closes_at = None
    round_.save(update_fields=["opens_at", "closes_at"])


def close_round_now(round_):
    now = timezone.now()
    if not round_.opens_at or round_.opens_at >= now:
        round_.opens_at = now - timezone.timedelta(seconds=1)
    round_.closes_at = now
    round_.save(update_fields=["opens_at", "closes_at"])


def show_marks(round_):
    """Every team sees its own marks of this round from now on."""
    round_.results_published_at = timezone.now()
    round_.save(update_fields=["results_published_at"])


def hide_marks(round_):
    """No team sees its marks any more, also when they came by themselves at a time chosen before."""
    round_.results_published_at = None
    if round_.marks_released():
        round_.release_marks_at = None
    round_.save(update_fields=["results_published_at", "release_marks_at"])


class MarkingClosed(Exception):
    pass


def _check_ratings(assignment, ratings: dict):
    """Every rating a whole number of stars from 1 to 5 for a criterion of this round, whatever page or tool sent it.
    Marks are never taken from the page: Score works them out from the stars and the criterion's maximum."""
    for criterion, value in ratings.items():
        if criterion.round_id != assignment.round_id:
            raise ValidationError("That criterion belongs to another round.")
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= STAR_SCALE:
            raise ValidationError(f"{criterion.label}: choose from 1 to {STAR_SCALE} stars.")


def _put_ratings(assignment, ratings: dict):
    """Store the stars given. A criterion left without stars keeps what it had (nothing, or marks typed in before
    star ratings): an unrated criterion never counts as zero."""
    for criterion, value in ratings.items():
        if value is None:
            continue
        score = Score.objects.filter(assignment=assignment, criterion=criterion).first() or Score(assignment=assignment, criterion=criterion)
        score.criterion, score.rating = criterion, value
        score.save()


def unrated(assignment) -> list:
    """The round's criteria this marksheet has nothing for yet."""
    given = set(assignment.scores.values_list("criterion_id", flat=True))
    return [c for c in assignment.round.criteria.all() if c.pk not in given]


@transaction.atomic
def save_ratings(assignment, ratings: dict, remarks: str, submit: bool, extras: dict | None = None):
    """Faculty saving their own marksheet. ratings: {criterion: 1-5 stars or None}. extras: comments, red flags,
    self-score, recommendation and "advance anyway" from the marksheet. Submitting needs every criterion rated."""
    assignment = Assignment.objects.select_for_update().select_related("round").get(pk=assignment.pk)
    if assignment.is_submitted:
        raise MarkingClosed("These marks are already submitted. Ask an admin if something needs changing.")
    if not assignment.round.is_open():
        raise MarkingClosed(f"Marking for {assignment.round} is closed.")
    _check_ratings(assignment, ratings)
    _put_ratings(assignment, ratings)
    if submit:
        missing = unrated(assignment)
        if missing:
            raise ValidationError("Rate every criterion before submitting: " + ", ".join(c.label for c in missing) + ".")
    assignment.remarks = remarks
    for key, value in (extras or {}).items():
        setattr(assignment, key, value if value is not None or key == "self_score" else getattr(assignment, key))
    if submit:
        assignment.submitted_at = timezone.now()
    assignment.save()
    return assignment


# --- Faculty self-registration --------------------------------------------------


class RequestError(Exception):
    pass


@transaction.atomic
def request_faculty(person, data):
    """A signed-in person asks to be faculty. Nothing is granted until an admin approves. For someone new, these are
    their details too."""
    from .models import FacultyRequest

    if person.is_faculty:
        raise RequestError("You're already faculty on the portal.")
    if FacultyRequest.objects.filter(person=person, status=FacultyRequest.Status.PENDING).exists():
        raise RequestError("Your request is already waiting for an admin.")
    if not person.profile_complete:
        person.full_name, person.phone = data["full_name"], data["phone"]
        person.branch, person.designation = data["department"], data["designation"]
        person.profile_completed_at = timezone.now()
        person.save()
    return FacultyRequest.objects.create(person=person, **data)


def _decision_email(req):
    from mailer.services import enqueue_email

    if not req.person.email:
        return
    if req.status == req.Status.APPROVED:
        subject = "You're registered as faculty"
        text = (
            f"Hello {req.full_name},\n\nAn admin approved your faculty registration on the {settings.CLUB_NAME} portal."
            + (f" You're on the faculty list for {req.event.title}." if req.event_id else "")
            + "\n\nSign in with your email and password as usual; the Judging page lists the teams allocated to you. "
            "Forgot your password? The sign-in page can email you a code to choose a new one.\n"
        )
    else:
        subject = "Your faculty registration"
        text = f"Hello {req.full_name},\n\nAn admin did not approve your faculty registration this time. Your account stays as it was.\n"
    if req.note:
        text += f"\nNote from the admin: {req.note}\n"
    enqueue_email(to=req.person.email, subject=subject, text=text, person=req.person)


@transaction.atomic
def approve_faculty_request(req, by, note="", allow_duplicates=False):
    """Make them faculty, and a judge at the event they chose. Refuses if the person looks like an existing account."""
    from .models import FacultyRequest

    req = FacultyRequest.objects.select_for_update(of=("self",)).select_related("person", "event").get(pk=req.pk)
    if req.status != FacultyRequest.Status.PENDING:
        raise RequestError("This request was already decided.")
    dupes = req.duplicates()
    if dupes and not allow_duplicates:
        names = ", ".join(f"{p.display_name} ({p.email or p.employee_id})" for p in dupes)
        raise RequestError(f"Possible duplicate: {names} already has this email or employee ID. Reject this request or fix the accounts first.")
    person = req.person
    person.full_name = person.full_name or req.full_name
    person.phone = person.phone or req.phone
    person.branch = person.branch or req.department
    if not person.employee_id and not dupes:
        person.employee_id = req.employee_id
    person.save()
    if req.event_id:
        if req.designation and not person.designation:
            person.designation = req.designation
            person.save(update_fields=["designation"])
        give_job(req.event, person, EventJob.Job.JUDGE, by=by)
    else:
        make_faculty(person)
    req.status, req.note, req.decided_by, req.decided_at = FacultyRequest.Status.APPROVED, note, by, timezone.now()
    req.save()
    _decision_email(req)
    return req


@transaction.atomic
def reject_faculty_request(req, by, note=""):
    from .models import FacultyRequest

    req = FacultyRequest.objects.select_for_update(of=("self",)).select_related("person").get(pk=req.pk)
    if req.status != FacultyRequest.Status.PENDING:
        raise RequestError("This request was already decided.")
    req.status, req.note, req.decided_by, req.decided_at = FacultyRequest.Status.REJECTED, note, by, timezone.now()
    req.save()
    _decision_email(req)
    return req


# --- Changing marks after the fact (admins, or organisers with the switch) -----------


def _marks_by_label(assignment):
    return {s.criterion.label: float(s.marks) for s in assignment.scores.select_related("criterion")}


@transaction.atomic
def change_marks(assignment, by, ratings: dict, reason: str, remarks=None):
    """Re-rate one allocation, recording who, when, why, and the marks before and after.
    ratings: {criterion: 1-5 stars or None}; None leaves that criterion as it was."""
    from .models import MarkChange

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Give a reason for changing these marks.")
    assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
    before = _marks_by_label(assignment)
    _check_ratings(assignment, ratings)
    _put_ratings(assignment, ratings)
    if remarks is not None:
        assignment.remarks = remarks
        assignment.save(update_fields=["remarks", "updated_at"])
    return MarkChange.objects.create(
        assignment=assignment, changed_by=by, reason=reason, before=before, after=_marks_by_label(assignment)
    )


@transaction.atomic
def reopen_marks(assignment, by, reason: str):
    """Let the faculty member edit a submitted marksheet again (while the round is open)."""
    from .models import MarkChange

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Give a reason for reopening.")
    assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
    if not assignment.submitted_at:
        raise ValidationError("These marks aren't submitted, so there's nothing to reopen.")
    assignment.submitted_at = None
    assignment.save(update_fields=["submitted_at", "updated_at"])
    marks = _marks_by_label(assignment)
    return MarkChange.objects.create(
        assignment=assignment, kind=MarkChange.Kind.REOPENED, changed_by=by, reason=reason, before=marks, after=marks
    )


# --- Teams, one row per team ------------------------------------------------------------------


MEMBER_PARTS = {
    "name": ["name", "full name", "student name"],
    "email": ["email", "email id", "mail", "mail id", "e mail"],
    "student_id": ["kl id", "id", "student id", "roll no", "roll number", "reg no", "registration number"],
    "phone": ["phone", "mobile", "contact", "phone number", "mobile number", "whatsapp"],
}


def member_aliases(n: int, part: str) -> list[str]:
    """Header spellings for member n's part, e.g. "member 2 email", "m2 email", "email 2", "leader email" for n = 1."""
    out = []
    for word in MEMBER_PARTS[part]:
        out += [f"member {n} {word}", f"member{n} {word}", f"m{n} {word}", f"{word} {n}", f"participant {n} {word}",
                f"student {n} {word}", f"team member {n} {word}"]
        if n == 1:
            out += [f"leader {word}", f"team leader {word}", f"lead {word}"]
    return [_key(a) for a in out]


TEAM_COLUMNS = {
    "team": ["team", "team name", "group", "group name"],
    "project_title": ["problem statement", "project", "project title", "title", "idea", "problem statement title", "ps"],
    "project_description": ["project description", "description", "abstract", "idea description", "problem statement description"],
    "room": ["room", "room no", "room number", "lab"],
    "mentor": ["mentor", "mentor email", "guide", "faculty mentor"],
}


def member_slots(data, max_size):
    """[(n, {"name", "email", "student_id", "phone"})] for the member slots that have anything in them."""
    slots = []
    for n in range(1, max_size + 1):
        values = {part: (data.get(f"m{n}_{part}") or "").strip() for part in MEMBER_PARTS}
        values["student_id"] = clean_id(values["student_id"])
        if any(values.values()):
            slots.append((n, values))
    return slots


@transaction.atomic
def import_teams(event, upload, by=None, columns=None, only_rows=None) -> ImportReport:
    """One row per team: name, project, mentor and members 1..max (member 1 is the leader). Members are found by
    email, then KL ID, or created as students, registered and put in the team."""
    report = ImportReport()
    headers, rows = read_rows(upload)
    max_size = event.team_size_max or 6
    if columns is None:
        spec = dict(TEAM_COLUMNS)
        for n in range(1, max_size + 1):
            for part in MEMBER_PARTS:
                spec[f"m{n}_{part}"] = member_aliases(n, part)
        columns = match_columns(headers, spec)
    if "team" not in columns.values():
        report.problems.append("The first row needs a Team name column.")
        return report
    seen_teams, seen_people = {}, {}
    for line, row in enumerate(rows, start=2):
        if only_rows is not None and line not in only_rows:
            continue
        data, extra = _row_data(headers, row, columns)
        name = clean_team_name(data.get("team"))
        if not name:
            report.problems.append(f"Row {line}: no team name.")
            continue
        slots = member_slots(data, max_size)
        problem = team_row_problem(event, line, name, slots, seen_teams, seen_people)
        if problem:
            report.problems.append(problem)
            continue
        try:
            report.added += _team_with_members(event, name, slots, data, extra, by)
        except _TeamRowRefused as exc:
            report.problems.append(f"Row {line}{exc}")
        else:
            report.created += 1
    return report


class _TeamRowRefused(Exception):
    """Why a team of the sheet was not made, to follow the number of its row."""


@transaction.atomic
def _team_with_members(event, name, slots, data, extra, by) -> list[int]:
    """Make the team of one row, with its members. Returns the places of those who had none at this event before."""
    try:
        team = new_team(event, name)
    except TeamError as exc:
        raise _TeamRowRefused(f": {exc}") from None
    team.project_title, team.project_description, team.extra = data.get("project_title") or "", data.get("project_description") or "", extra
    team.room = get_room(event, data["room"]) if data.get("room") else None
    team.save()
    if data.get("mentor"):
        mentor = _find_faculty(event.jobs.faculty(), data["mentor"])
        set_mentor(team, mentor.person if mentor else None, data["mentor"], by=by)
    new_here = []
    for n, member in slots:
        try:
            added = add_person(event, who_in_row(member), source=Registration.Source.IMPORT, by=by)
            join(added.registration, team)
        except (RegistrationError, TeamError) as exc:
            raise _TeamRowRefused(f", member {n}: {exc}") from None
        if added.new_here:
            new_here.append(added.registration.pk)
    return new_here


def team_row_problem(event, line, name, slots, seen_teams, seen_people) -> str:
    """Why this team row can't be imported, or "". Tracks teams and people seen earlier in the file."""
    low, high = event.team_size_min or 1, event.team_size_max or 6
    name = clean_team_name(name)
    if name.lower() in seen_teams:
        return f"Row {line}: the team name \"{name}\" is also in row {seen_teams[name.lower()]}."
    seen_teams[name.lower()] = line
    if find_team(event, name):
        return f"Row {line}: there is already a team called \"{name}\" in this event."
    if not low <= len(slots) <= high:
        return f"Row {line}: {name} has {len(slots)} member(s); teams here have {low} to {high}."
    for n, m in slots:
        if not (m["email"] or m["student_id"]):
            return f"Row {line}, member {n}: needs an email or a KL ID."
        for key in ("email", "student_id"):
            value = normalise_email(m[key]) if key == "email" else m[key].lower()
            if value and value in seen_people:
                return f"Row {line}, member {n}: {m[key]} is also in {seen_people[value]}."
            if value:
                seen_people[value] = f"row {line}"
        match = find(email=m["email"], student_id=m["student_id"])
        if match.problem:
            return f"Row {line}, member {n}: {match.problem}."
        if match.person:
            taken = TeamMember.objects.filter(team__event=event, registration__person=match.person).select_related("team").first()
            if taken:
                return f"Row {line}, member {n}: {match.person.display_name} is already in team {taken.team.name}."
    return ""


# --- Volunteers' rooms, and who does what from Excel -----------------------------------------------------


class RoomsRefused(Exception):
    """Why someone can't look after these rooms, in words for the page."""


def set_volunteer_rooms(job, rooms):
    """The rooms a volunteer looks after. They take attendance there, so they never judge a team in one of them."""
    judged = (Assignment.objects.filter(round__event=job.event, faculty__person=job.person, team__room__in=rooms)
              .order_by("team__room__name", "team__name").values_list("team__name", "team__room__name").distinct())
    if judged:
        raise RoomsRefused(" ".join(f"{job.person.display_name} judges {team} in {room}, so they can't volunteer there." for team, room in judged))
    job.rooms.set(rooms)


def rooms_from_text(event, text) -> tuple[list, list[str]]:
    """("L502, L503" -> [Room, Room], [codes not found in this event])."""
    from .models import clean_room_code

    rooms, unknown = [], []
    for part in re.split(r"[,;/\n]+", str(text or "")):
        code = clean_room_code(part)
        if not code:
            continue
        room = Room.objects.filter(event=event, name__iexact=code).first()
        if room is None:
            unknown.append(part.strip())
        elif room not in rooms:
            rooms.append(room)
    return rooms, unknown


JOB_COLUMNS = {
    "name": PERSON_COLUMNS["name"] + ["organiser", "organiser name", "volunteer", "volunteer name", "mentor", "mentor name"],
    "role": ["role", "job", "type", "organiser or volunteer", "as"],
    "employee_id": PERSON_COLUMNS["employee_id"],
    "student_id": PERSON_COLUMNS["student_id"],
    "email": PERSON_COLUMNS["email"],
    "phone": PERSON_COLUMNS["phone"],
    "rooms": ["rooms", "room", "room numbers", "rooms to look after", "assigned rooms"],
}
# The first letters of what a sheet may call each job. Supervisors and coordinators are organisers.
JOB_WORDS = {"org": EventJob.Job.ORGANISER, "sup": EventJob.Job.ORGANISER, "coo": EventJob.Job.ORGANISER,
             "vol": EventJob.Job.VOLUNTEER, "men": EventJob.Job.MENTOR}
YES_WORDS, NO_WORDS = {"yes", "y", "true", "1", "on", "allow", "allowed"}, {"no", "n", "false", "0", "off", "deny"}


def roles_in_a_sheet(event) -> str:
    """"Organiser, Volunteer or Mentor": what the Role column can say at this event."""
    return get_text_list([EventJob.Job(job).label for job in jobs_at(event) if job in JOB_WORDS.values()], "or")


def switch_columns() -> dict[str, list[str]]:
    """{part: headers that mean it}, such as "Change marks" or "can_change_marks". A row's job decides which ones it can have."""
    out = {}
    for parts in PARTS.values():
        for name, part in parts.items():
            headers = out.setdefault(name, [])
            headers += [h for h in map(_key, (part.label, name, f"can {part.label}", f"can {name}", part.also)) if h and h not in headers]
    return out


def _switches(data, job) -> tuple[dict[str, bool], list[str]]:
    """The Yes and No columns of this row that mean something for this job, and the cells that say something else."""
    switches, unread = {}, []
    for name, part in PARTS.get(job, {}).items():
        word = _key(data.get(name))
        if word in YES_WORDS | NO_WORDS:
            switches[name] = word in YES_WORDS
        elif word:
            unread.append(f"\"{data[name]}\" under {part.label}")
    return switches, unread


@transaction.atomic
def import_people(event, upload, by=None, columns=None, only_rows=None) -> ImportReport:
    """Who does what, one row per person: Name, Role (organiser, volunteer or mentor), an employee ID or a KL ID, and
    optional Email, Phone and (volunteers) Rooms such as "L502, L503". Switches can be columns too (Yes/No)."""
    report = ImportReport()
    headers, rows = read_rows(upload)
    columns = columns if columns is not None else match_columns(headers, {**JOB_COLUMNS, **switch_columns()})
    used = set(columns.values())
    if not {"name", "role"} <= used or not ({"employee_id", "student_id"} & used):
        report.problems.append("The first row needs Name, Role and an Employee ID or KL ID column.")
        return report
    for line, row in enumerate(rows, start=2):
        if only_rows is not None and line not in only_rows:
            continue
        data, _ = _row_data(headers, row, columns)
        job = JOB_WORDS.get(_key(data.get("role"))[:3])
        if job not in jobs_at(event):
            report.problems.append(f"Row {line}: the role \"{data.get('role') or ''}\" isn't {roles_in_a_sheet(event)}.")
            continue
        employee_id = clean_id(data.get("employee_id"))
        if bool(employee_id) == bool(clean_id(data.get("student_id"))):
            report.problems.append(f"Row {line}: needs an employee ID or a KL ID, and only one of them.")
            continue
        if job in EventJob.FOR_FACULTY and not employee_id:
            report.problems.append(f"Row {line}: a mentor is a faculty member, so this row needs an employee ID.")
            continue
        rooms, unknown = rooms_from_text(event, data.get("rooms")) if job == EventJob.Job.VOLUNTEER else ([], [])
        if unknown:
            report.problems.append(f"Row {line}: no room {', '.join(unknown)} in this event. Add the rooms first.")
            continue
        switches, unread = _switches(data, job)
        try:
            with transaction.atomic():
                found = person_from_row(data)
                if found.problem:
                    report.problems.append(f"Row {line}: {found.problem}.")
                    continue
                given, created = give_job(event, found.person, job, switches=switches, by=by)
                if rooms:
                    set_volunteer_rooms(given, rooms)
                if job == EventJob.Job.MENTOR:
                    claim_teams(given)
        except RoomsRefused as exc:
            report.problems.append(f"Row {line}: {exc}")
            continue
        report.warnings += [f"Row {line}: {cell} isn't Yes or No, so that switch stayed as it was." for cell in unread]
        report.created += created
        report.updated += not created
    return report
