"""Someone who came, for the tests of what follows from that."""

from attendance.models import Presence
from attendance.services import list_to_tick, note


def tick_here(registration, *, by) -> Presence:
    """They get a tick on the list that is for now."""
    return note(list_to_tick(registration.event), registration, True, by=by)[0]
