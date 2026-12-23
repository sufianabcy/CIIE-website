"""Looking things up at a hackathon."""

from access.parts import RUN_EVENT
from access.selectors import event_for
from events.models import Event


def hackathon_for(request, slug, action=RUN_EVENT) -> Event:
    """The hackathon at this address, for a page that needs this right there. Refuses the page when they don't have it."""
    return event_for(request.user, slug, action, kind=Event.Kind.HACKATHON)
