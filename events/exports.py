"""What the Excel files of an event have in common: the columns about a person, and the sheet that says the file is a copy.
Each module makes its own files, and home/exports.py lists them all."""

from django.conf import settings
from django.utils import timezone

PERSON_HEADERS = ["Name", "Email", "Phone", "Institution", "Branch", "Year", "KL ID", "KL verified"]


def name_of(person) -> str:
    return person.display_name if person else ""


def person_columns(p) -> list:
    return [p.full_name, p.email or "", p.phone, p.institution, p.branch, p.year_of_study, p.student_id, "Yes" if p.is_kl_verified else "No"]


def id_label(event) -> str:
    """The unique code of a place at the event. Where nobody has a pass, it is only a number to tell people apart."""
    return "Pass code" if event.has("pass") else "Registration ID"


def only_if_filled(event) -> set[str]:
    """What not every event has. Most of it is always in the sheets of a hackathon, so that they all look the same."""
    seldom = {"Problem", "Link"}
    return seldom if event.is_hackathon else seldom | {
        "Gate", "Team", "Team no", "Block", "Floor", "Room", "Mentor", "Idea", "About the idea", "Category", "Members' KL IDs",
        "Self-score", "Self-score gap (faculty % minus self-score %)", "Red flags", "Recommendation", "Recommends advancing anyway",
    }


def about_this_file(book, event, kind, user) -> None:
    book.add_words("About this file", [
        ("This file is a copy, not the record.", ""),
        ("The record lives in the portal. Fix mistakes there, then export again.", ""),
        ("Event", event.title),
        ("Event date", event.starts_at),
        ("File", kind),
        ("Exported at", timezone.now()),
        ("Exported by", name_of(user)),
        ("Practice event", "Yes: keep out of reports" if event.is_practice else "No"),
        ("Portal", settings.SITE_URL),
    ])
