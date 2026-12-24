"""A ready file for every sheet that can be uploaded: the columns to fill in, an example, and what goes in each column.

It is made from the columns that an upload reads (imports.targets), so it always fits its event: an event open to other
colleges takes an email where the others need a KL ID, and every question at sign-up has a column of its own.
"""

import re

from django.utils.text import capfirst, slugify

from access.models import EventJob
from access.parts import jobs_at
from people.finder import kl_email_for
from spreadsheets.writing import Book
from teams.selectors import size_limits

from . import services
from .imports import auto_match, sheet_words, targets

# --- Made-up people and teams. They are the same in every example, so that the sheets of one event fit together. ---------

NAMES = ["Asha Rao", "Ravi Kumar", "Kiran Das", "Divya Nair", "Imran Khan", "Meera Iyer", "Arnav Gupta", "Fatima Sheikh"]
FROM_ELSEWHERE = {"name": "Neha Joshi", "email": "neha.joshi@example.com", "phone": "9000000099", "institution": "Another College"}
JUDGE = {"name": "Dr. A. Example", "employee_id": "1201", "email": "a.example@example.com", "designation": "Professor", "branch": "CSE"}
MENTOR = {"name": "Dr. B. Example", "employee_id": "1202", "email": "b.example@example.com"}
ORGANISER = {"name": "C. Example", "employee_id": "1203", "email": "c.example@example.com"}
PROJECT = {"project_title": "Smart attendance", "project_description": "A camera at the door ticks who is here.", "category": "Campus",
           "link": "https://example.com/our-slides", "room": "L502", "mentor": MENTOR["email"]}


def _student(n) -> dict:
    student_id = str(2300000000 + n)
    return {"name": NAMES[n % len(NAMES) - 1], "student_id": student_id, "email": kl_email_for(student_id), "phone": str(9000000000 + n)}


def _example_rows(event, kind) -> list[dict]:
    """The rows of the example, by the key of each column. The event may have no column for some of it."""
    first_problem = event.problems.first()
    project = {**PROJECT, "problem": first_problem.title if first_problem else ""}
    if kind == "students":
        team = {"institution": "KL University", "branch": "CSE", "year": "3", "team": "Bright Minds", "team_number": "1"}
        no_team = {**(_student(3) if event.needs_kl_ids else FROM_ELSEWHERE), "branch": "ECE", "year": "2"}
        return [{**_student(1), **team, **project}, {**_student(2), **team}, no_team]
    if kind == "teams":
        smallest, largest = size_limits(event)
        size = max(smallest, min(2, largest))
        members = {f"m{n}_{part}": _student(10 + n)[part] for n in range(1, size + 1) for part in services.MEMBER_PARTS}
        return [{"team": "Green Loop", **project, **members}]
    if kind == "faculty":
        return [JUDGE]
    if kind == "people":
        rows = {EventJob.Job.ORGANISER: ORGANISER, EventJob.Job.VOLUNTEER: {**_student(9), "rooms": "L502"}, EventJob.Job.MENTOR: MENTOR}
        return [{**row, "role": job.label} for job, row in rows.items() if job in jobs_at(event)]
    if kind == "rooms":
        return [{"name": "L502", "capacity": "4"}]
    first = event.rounds.first()
    return [{"round": first.name if first else "Round 1", "faculty": JUDGE["email"], "team": "Bright Minds"}]


# --- What goes in a column ------------------------------------------------------------------------------------------------

ONCE_A_TEAM = "One row of each team is enough."
PROBLEM, LINK = "Its title or its number on the list.", "A web address that opens for anyone with the link."
NOTES = {  # by sheet and column, where the label alone doesn't say it
    ("students", "team"): "The same name on each row makes a team. Empty: not in a team.",
    ("students", "team_number"): "The same number on each row makes a team, and its first row is the leader.",
    ("students", "project_title"): ONCE_A_TEAM,
    ("students", "project_description"): ONCE_A_TEAM,
    ("students", "category"): ONCE_A_TEAM,
    ("students", "problem"): f"{PROBLEM} {ONCE_A_TEAM}",
    ("students", "link"): f"{LINK} {ONCE_A_TEAM}",
    ("students", "room"): f"Like L502. {ONCE_A_TEAM}",
    ("students", "mentor"): f"Their email, employee ID or name. {ONCE_A_TEAM}",
    ("teams", "m1_name"): "Member 1 leads the team. Each member needs an email or a KL ID.",
    ("teams", "problem"): PROBLEM,
    ("teams", "link"): LINK,
    ("teams", "room"): "Like L502",
    ("teams", "mentor"): "Their email, employee ID or name",
    ("people", "employee_id"): "For teachers and staff. Each row needs an employee ID or a KL ID.",
    ("people", "student_id"): "For students",
    ("rooms", "capacity"): "How many teams fit. Can stay empty.",
    ("allocations", "round"): "Its name or its number",
    ("allocations", "room"): "Every team in that room",
}
TAKES = {  # by the type of a question at sign-up, or of a detail that the organisers added: (what to write, an example)
    "choice": ("One of these: {}", ""),
    "multi_choice": ("One or more of these, with commas between them: {}", ""),
    "yes_no": ("Yes or No", "Yes"),
    "number": ("A number", "2"),
    "date": ("A date, like 15-06-2005", "15-06-2005"),
    "link": ("A web address", "https://example.com/my-work"),
    "email": ("An email address", "asha@example.com"),
    "phone": ("A phone number", "9000000001"),
}


def _asked(target):
    """(the type of the question or added detail that this column answers, its choices), or (None, []) for any other column."""
    if target.question:
        return target.question.kind, list(map(str, target.question.options))
    return (target.defn.kind, list(target.defn.choices)) if target.key.startswith("f:") else (None, [])


def _note(event, kind, target) -> str:
    asked, choices = _asked(target)
    if asked:
        return TAKES.get(asked, ("Their own words", ""))[0].format(", ".join(choices))
    if kind == "students" and target.key in ("student_id", "email"):
        if not event.needs_kl_ids:
            return "An email or a KL ID: one of the two tells people apart."
        return "It tells people apart: whoever is here already is updated, never added twice." if target.required else "Can stay empty."
    in_brackets = re.search(r"\((.+)\)", target.label) if kind != "teams" else None
    return NOTES.get((kind, target.key)) or (capfirst(in_brackets[1]) if in_brackets else "")


def _example(target, row) -> str:
    asked, choices = _asked(target)
    if asked:
        return choices[0] if choices else TAKES.get(asked, ("", "Their own words"))[1]
    return row.get(target.key, "")


# --- The file --------------------------------------------------------------------------------------------------------------


def _headings(columns) -> list[str]:
    """A name over each column: a short one, or its whole label where an upload would take the short one for something else.
    The columns that a sheet must have get a star, as on the page that asks what each column is."""
    short = [target.question.label if target.question else re.sub(r"\s*\(.*?\)", "", target.label) for target in columns]
    read_as = auto_match(short, columns)
    return [(name if read_as[target.key] == i else target.label) + (" *" if target.required else "")
            for i, (name, target) in enumerate(zip(short, columns))]


def sample_file(event, kind) -> tuple[str, bytes]:
    """(its name, the file). The first sheet is empty but for its headings, and that is the one an upload reads."""
    columns = sorted(targets(event, kind), key=lambda target: not target.required)
    headings = _headings(columns)
    # What few sheets need is only listed on the last sheet: every switch of a job, and teams made by number.
    extra = set(services.switch_columns()) if kind == "people" else set() if event.is_hackathon else {"team_number"}
    shown = [i for i, target in enumerate(columns) if target.key not in extra]
    names = [headings[i] for i in shown]
    example = [[_example(columns[i], row) for i in shown] for row in _example_rows(event, kind)]
    book = Book()
    book.add("Fill this in", names, [], text_columns=names, wide_enough_for=example)  # an ID or a date stays as it was typed
    book.add("Example", names, example)
    book.add("What goes in", ["Column", "Must be there", "What to write"],
             [[headings[i].removesuffix(" *"), "Yes" if target.required else "" if i in shown else "Add it if you need it", _note(event, kind, target)]
              for i, target in enumerate(columns)])
    return f"{event.slug}-{slugify(sheet_words(event, kind).name)}-sample.xlsx", book.content()
