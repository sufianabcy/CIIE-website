"""The building blocks of an event: everything an event can have, such as teams, or a list of names to tick.

A kind of event is a ready-made set of blocks (EventKind). A new event starts with the set of its kind, and after that its own
list counts, so one event can differ from the others of its kind:

    event.has("teams")          in Python
    "teams" in event.blocks     in a template

The blocks are in the order in which an event goes through them.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Block:
    label: str
    help: str
    needs: str = ""  # a block that this one can't do without
    ready: bool = True  # False: an event can have it already, and it shows up as soon as the website can do it


BLOCKS = {
    "signup": Block("People sign up on the website", "They take a place themselves, on the event's page."),
    "excel": Block("Add people from an Excel sheet", "An organiser uploads a list, and everyone in it has a place."),
    "questions": Block("Extra questions at sign-up", "Such as a T-shirt size, or what someone hopes to learn.", needs="signup"),
    "yes": Block("The admin says yes first", "Nobody sees the event until an admin has looked at it."),
    "teams": Block("People come in teams", "Each team has a name and its members."),
    "problems": Block("Teams pick a problem to solve", "From a list that the organisers make.", needs="teams", ready=False),
    "ideas": Block("Teams send in their idea or slides", "Before a date that the organisers choose.", needs="teams", ready=False),
    "pass": Block("Everyone gets a QR pass", "To show at the door, where someone scans it."),
    "names": Block("Tick names on a list", "Organisers and volunteers mark who came."),
    "rooms": Block("Every team gets a room", "Volunteers look after rooms, and take attendance room by room.", needs="teams"),
    "times": Block("Every team gets a time", "So nobody waits all day for their turn.", needs="teams", ready=False),
    "mentors": Block("Someone guides the teams", "Faculty members help their teams, and never judge them.", needs="teams"),
    "judges": Block("Judges give marks", "Faculty members mark the teams that the organisers give them.", needs="teams"),
    "rounds": Block("More than one round", "The best teams of a round go on to the next one.", needs="judges"),
    "winners": Block("Show the winners", "On the event's page, once two people have checked them."),
    "certificates": Block("Certificates", "Everyone who came can download one.", ready=False),
    "feedback": Block("Ask how it was", "A few questions for everyone who came.", ready=False),
    "report": Block("Report for the college", "Its numbers are counted by the website."),
}

# The kinds that a new copy of the website starts with. Admins change them, and add others, on the website itself.
FIRST_KINDS = [
    {
        "slug": "session", "name": "2-hour session", "summary": "A talk, a workshop or an activity.", "kl_only": True, "hours": 2,
        "blocks": ["signup", "excel", "names", "certificates", "feedback", "report"],
    },
    {
        "slug": "ideathon", "name": "Ideathon", "summary": "Teams think up ideas, and judges choose the best.", "kl_only": False,
        "blocks": ["signup", "excel", "questions", "yes", "teams", "problems", "ideas", "names", "judges", "rounds", "winners",
                   "certificates", "report"],
    },
    {
        "slug": "pitching", "name": "Pitching", "summary": "Teams show their idea to judges, one after another.", "kl_only": True,
        "blocks": ["signup", "excel", "yes", "teams", "problems", "ideas", "names", "times", "judges", "rounds", "winners",
                   "certificates", "report"],
    },
    {
        "slug": "hackathon", "name": "Hackathon", "summary": "Teams build something, in rooms, with mentors and judges.", "kl_only": True,
        "blocks": ["signup", "excel", "questions", "yes", "teams", "problems", "ideas", "names", "rooms", "times", "mentors",
                   "judges", "rounds", "winners", "certificates", "report"],
    },
    {
        "slug": "normal", "name": "Event", "summary": "Sign-up, a QR pass and check-in at the door.", "kl_only": False, "is_offered": False,
        "blocks": ["signup", "questions", "pass", "names", "winners", "report"],
    },
]


def in_order(names) -> list[str]:
    """These blocks in their usual order, each once."""
    return [name for name in BLOCKS if name in names]


def missing_from(names) -> list[tuple[Block, Block]]:
    """[(a block, the one it needs)] for each block that can't do its work because the one it needs isn't there."""
    return [(BLOCKS[name], BLOCKS[BLOCKS[name].needs]) for name in in_order(names) if BLOCKS[name].needs and BLOCKS[name].needs not in names]
