"""The parts of an event's work that a job can be given, each with a switch.

An organiser runs one event. What else they may do there is in ORGANISER_PARTS, and an admin switches each part on or
off for one person at one event. A volunteer helps on the day: VOLUNTEER_PARTS has nothing about marks, so no switch
can ever show them any. Judges and mentors have no switches: a judge marks their own teams, a mentor sees theirs.
"""

from dataclasses import dataclass

RUN_EVENT = "run_event"  # what every organiser may do, with no switch: open the event's pages for organisers


@dataclass(frozen=True)
class Part:
    label: str
    help: str
    on: bool  # for someone who has just been given the job
    block: str = ""  # it only means something at an event with this block (events/blocks.py)
    also: str = ""  # another name for its column in an Excel sheet


ORGANISER_PARTS = {
    "edit_event": Part("Edit the event page", "Change the event's details and questions, and see who registered.", True),
    "give_jobs": Part("Add volunteers", "Give people the volunteer job at this event, and take it away again.", True),
    "see_marks": Part("View all marks", "See every faculty member's marks on the marks page.", True, "judges"),
    "edit_teams": Part("Edit people and teams", "Add and change people and their teams: what each team works on, where it sits and when it is on.", True,
                       also="Edit rooms, teams and students"),
    "edit_allocations": Part("Edit allocations", "Choose which teams each judge marks in each round.", True, "judges"),
    "edit_rounds": Part("Edit round times", "Change when rounds open and close, including Open now and Close now.", True, "judges"),
    "download": Part("Download Excel files", "Download this event's Excel files.", True),
    "change_marks": Part("Change marks", "Change any faculty member's marks, even after they submit. A reason is recorded.", False, "judges"),
    "reopen_marks": Part("Reopen marksheets", "Let a faculty member edit marks they already submitted.", False, "judges"),
    "publish": Part("Publish results", "Publish or hide round results, and switch \"show jury to students\".", False, "judges"),
    "make_logins": Part("Make faculty passwords", "Make or reset temporary passwords for this event's faculty.", False, "judges"),
    "import": Part("Import Excel", "Upload Excel files: people, and where the event has them teams, faculty and allocations.", False, "excel"),
    "approve_requests": Part("Approve faculty requests", "Approve or reject faculty requests that chose this event.", False, "judges"),
    "add_judges": Part("Add and edit faculty", "Add people to this event's faculty list and edit their details.", False, "judges"),
    "take_attendance": Part("Take attendance", "Mark who came. With rooms: teams and faculty, present or absent in each round.", True, "names"),
    "see_floors": Part("See floor lists", "Open the By floor page, and print or export it.", True, "rooms"),
    "email_people": Part("Email participants", "Send sign-in invites to everyone who takes part.", False, "teams"),
    "manage_fields": Part("Manage fields and imports", "Define the student and faculty detail fields, and match Excel columns on import.", False, "teams"),
}

VOLUNTEER_PARTS = {
    "take_attendance": Part("Take attendance", "Mark who came. With rooms: teams and their members, present or absent.", True, "names",
                            also="Team attendance"),
    "judge_attendance": Part("Faculty attendance", "Mark faculty present or absent in each round.", True, "rooms"),
    "see_progress": Part("See marking progress", "See which teams each faculty member has submitted marks for (never the marks).", True, "rooms"),
    "see_floors": Part("See floor lists", "Open the By floor page, and print or export it.", True, "rooms"),
}

PARTS = {"organiser": ORGANISER_PARTS, "volunteer": VOLUNTEER_PARTS}

JOB_NEEDS = {"volunteer": "names", "judge": "judges", "mentor": "mentors"}  # {job: the block without which an event has none}

# What an organiser may do because they may do the other: the volunteers' finer switches.
FOLLOWS = {"judge_attendance": "take_attendance", "see_progress": "see_floors"}

# How an organiser's switches are grouped on the page (each is in one group).
GROUPS = [
    ("Event", ["edit_event"]),
    ("Teams", ["edit_teams"]),
    ("Rooms and allocation", ["edit_allocations"]),
    ("Rounds and rubric", ["edit_rounds", "publish"]),
    ("Marks", ["see_marks", "change_marks", "reopen_marks", "download"]),
    ("People", ["give_jobs", "add_judges", "approve_requests", "make_logins", "email_people", "import", "manage_fields"]),
    ("Day of the event", ["take_attendance", "see_floors"]),
]


# Ready-made sets of an organiser's switches. An admin can still change single ones afterwards; the rest are off.
PRESETS = {
    "floor": ("Floor organiser", "Attendance and floor lists; they can look at teams but not change them.", ["take_attendance", "see_floors"]),
    "marks": ("Marks organiser", "View and change marks (with a reason), reopen marksheets, download Excel.",
              ["see_marks", "change_marks", "reopen_marks", "download"]),
    "lead": ("Lead organiser", "Everything except publishing results.", [name for name in ORGANISER_PARTS if name != "publish"]),
}


def presets_for(event) -> dict[str, tuple]:
    """The ready-made sets that mean something at this event. They are for the bigger ones, with judges."""
    return {key: preset for key, preset in PRESETS.items() if event.has("judges") and (key != "floor" or event.has("rooms"))}


def jobs_at(event) -> list[str]:
    """The jobs that people can have at this event."""
    return ["organiser", *(job for job, block in JOB_NEEDS.items() if event.has(block))]


def parts_of(job: str, event) -> dict[str, Part]:
    """The parts that mean something for this job at this event, in the order the page shows them."""
    return {name: part for name, part in PARTS.get(job, {}).items() if not part.block or event.has(part.block)}
