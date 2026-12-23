"""What someone may do at an event. Every page asks here, so a right means the same wherever it is checked.

    can(person, "edit_teams", event)    True or False
    must(person, "edit_teams", event)   refuses the page when they may not
    Rights(person, event)               the same answers for many questions, with one look at the database

An admin may do everything. For anyone else it depends on the jobs they have at that event, and on the parts an admin
has switched on for them (access/parts.py). Whether someone is a student or a faculty member never decides it.
"""

from django.core.exceptions import PermissionDenied

from .models import EventJob, EventStarter
from .parts import ORGANISER_PARTS, RUN_EVENT, VOLUNTEER_PARTS

ACTIONS = {RUN_EVENT, *ORGANISER_PARTS, *VOLUNTEER_PARTS}

# What an organiser needs to give someone each job. Only an admin makes someone an organiser.
GIVEN_WITH = {EventJob.Job.VOLUNTEER: "give_jobs", EventJob.Job.JUDGE: "add_judges", EventJob.Job.MENTOR: "add_judges"}


def is_admin(person) -> bool:
    return bool(person.is_authenticated and person.is_portal_admin)


def may_start_events(person) -> bool:
    """Admins, and the people an admin put on the list."""
    return is_admin(person) or (person.is_authenticated and EventStarter.objects.filter(person=person).exists())


def check_known(action: str) -> None:
    if action not in ACTIONS:
        raise ValueError(f"No such action: {action}")


class Rights:
    """What one person may do at one event: rights.can("edit_teams") in a view, can.edit_teams in a template."""

    def __init__(self, person, event, jobs=None):
        """jobs: the ones they have at this event now, when they are known already."""
        if jobs is None:
            jobs = event.jobs.current().filter(person=person) if person.is_authenticated else []
        self.is_admin = is_admin(person)
        self.jobs = {row.job: row for row in jobs}

    def can(self, action: str) -> bool:
        check_known(action)
        return self.is_admin or any(row.allows(action) for row in self.jobs.values())

    def can_everywhere(self, action: str) -> bool:
        """As an admin or an organiser: at the whole event, not only in the rooms a volunteer looks after."""
        check_known(action)
        organiser = self.jobs.get(EventJob.Job.ORGANISER)
        return self.is_admin or bool(organiser and organiser.allows(action))

    def can_give(self, job: str) -> bool:
        """Whether they may give people this job here, and take it away again."""
        return self.is_admin or (job in GIVEN_WITH and self.can(GIVEN_WITH[job]))

    def __getitem__(self, action: str) -> bool:
        return self.can(action)


def can(person, action: str, event) -> bool:
    return Rights(person, event).can(action)


def must(person, action: str, event) -> None:
    if not can(person, action, event):
        raise PermissionDenied
