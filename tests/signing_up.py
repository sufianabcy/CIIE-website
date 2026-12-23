"""Filling in the boxes for a new team, on the sign-up page or on My team."""


def new_team(name, *teammates):
    """What the page sends: teammates are KL IDs or emails, or (that, their name) for someone who is new here."""
    boxes = {"team-lead": "yes", "team-name": name, "mates-TOTAL_FORMS": len(teammates), "mates-INITIAL_FORMS": 0}
    for n, mate in enumerate(teammates):
        who, their_name = mate if isinstance(mate, tuple) else (mate, "")
        boxes |= {f"mates-{n}-who": who, f"mates-{n}-name": their_name}
    return boxes
