"""Looking things up about teams: the rules of an event for them, who is in which one, and whether they can still change."""

from django.db.models import Count, Q
from django.shortcuts import get_object_or_404

from events.models import Event
from registrations.models import Registration

from .models import Team, TeamMember, TeamRules, clean_team_name, team_number_order


# --- The rules of an event ----------------------------------------------------------------------


def rules_of(event) -> TeamRules:
    """The event's own rules for its teams, or the defaults."""
    return getattr(event, "team_rules", None) or TeamRules(event=event)


def size_limits(event) -> tuple[int, int]:
    rules = rules_of(event)
    return rules.smallest, rules.largest


def locked_reason(event) -> str:
    """Why people can't make teams or change their own right now, or "" when they can."""
    if not rules_of(event).people_make_teams:
        return "The organisers have locked teams."
    if event.teams.filter(assignments__isnull=False).exists():
        if not event.is_hackathon:
            return "Teams can't change any more, because the judges know which ones they mark."
        return "Teams are locked: faculty have been allocated to judge them."
    return ""


# --- Teams and the people in them ---------------------------------------------------------------


def teams_in_order(event) -> list[Team]:
    """The teams of an event, each with its .size: those with a number first, 2 before 10, then the others by name."""
    return sorted(Team.objects.filter(event=event).annotate(size=Count("members")), key=team_number_order)


def find_team(event, name) -> Team | None:
    """The team with this name at this event, ignoring case and extra spaces, as the database compares them."""
    name = clean_team_name(name)
    return Team.objects.filter(event=event, name__iexact=name).first() if name else None


def membership_of(registration) -> TeamMember | None:
    return TeamMember.objects.filter(registration=registration).select_related("team").first()


def not_in_a_team(event):
    """The people who have a place at this event and are in no team."""
    return event.registrations.with_a_place().filter(team_membership=None).select_related("person").order_by("person__full_name")


def own_place(person, slug) -> Registration:
    """The place that someone has at an event with teams, or a 404. A draft is hidden from everyone who takes part in it."""
    return get_object_or_404(
        Registration.objects.select_related("event__kind", "person"), ~Q(event__status=Event.Status.DRAFT),
        event__slug=slug, event__blocks__contains=["teams"], person=person, status=Registration.Status.CONFIRMED,
    )


# --- What is recorded for a team ----------------------------------------------------------------


def is_used(team) -> bool:
    """Judges, marks, attendance or a decision of a round are recorded for it: it is never deleted by itself."""
    return team.assignments.exists() or team.presences.exists() or team.attendance.exists() or team.outcomes.exists()


def named_after(team, person) -> bool:
    """The team's name is only this person's name, email or KL ID: a team that was made up for one person."""
    return clean_team_name(team.name).lower() in {clean_team_name(v).lower() for v in (person.full_name, person.email, person.student_id) if v}


def made_up_teams(event) -> tuple[list[Team], list[tuple[Team, str]]]:
    """The teams of one that are named after their only member, as older sheets made them: the ones to dissolve, and the ones
    to keep, each with what is recorded for it."""
    dissolve, keep = [], []
    teams = Team.objects.filter(event=event).annotate(size=Count("members")).filter(size=1).order_by("name")
    for team in teams.prefetch_related("members__registration__person"):
        if not named_after(team, team.members.all()[0].registration.person):
            continue
        reasons = [label for label, used in (("allocations", team.assignments.exists()),
                                             ("marks", team.assignments.filter(scores__isnull=False).exists()),
                                             ("attendance", team.presences.exists() or team.attendance.exists()),
                                             ("a round decision", team.outcomes.exists())) if used]
        if reasons:
            keep.append((team, "has " + ", ".join(reasons)))
        else:
            dissolve.append(team)
    return dissolve, keep
