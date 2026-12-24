"""Who is in which team, and in which room a team sits. Everything that puts people in teams, moves them or takes them out comes
here: the organisers' pages, the Excel sheets, signing up as a team, and what students do with their own team. So these rules
hold everywhere:

- Someone is in one team at most at an event. Joining another means leaving the first.
- A team has one leader at most. Whoever joins a team without a leader leads it, and when the leader leaves, the lead goes to
  whoever has been in the team longest.
- A team that has judges, marks, attendance or a decision of a round is never deleted only because it is empty.
"""

from django.db import IntegrityError, transaction

from access.models import EventJob
from access.services import give_job
from registrations.models import Registration
from spreadsheets.reading import plain

from .models import Room, Team, TeamMember, TeamRules, clean_team_name
from .selectors import find_team, is_used, locked_reason, made_up_teams, membership_of, size_limits


class TeamError(Exception):
    """A change to a team that can't be made, with the reason to show. For a page with boxes to fill in, also where to show
    it: box is the one it is about, and lines are the teammates that something is wrong with, {place in the list: TeamError}."""

    def __init__(self, reason, *, box=None, lines=None):
        super().__init__(reason)
        self.box, self.lines = box, lines or {}


@transaction.atomic
def set_rules(event, **values) -> TeamRules:
    """Change how teams work at this event: any of the values of TeamRules."""
    rules, _ = TeamRules.objects.select_for_update().get_or_create(event=event)
    for name, value in values.items():
        setattr(rules, name, value)
    rules.save()
    event.team_rules = rules
    return rules


# --- Going in and out ---------------------------------------------------------------------------


def _name_taken(name) -> TeamError:
    return TeamError(f"Another team already has the name \"{name}\". Choose another name.", box="name")


def new_team(event, name) -> Team:
    name = clean_team_name(name)
    if not name:
        raise TeamError("Give the team a name.", box="name")
    if find_team(event, name):
        raise _name_taken(name)
    try:
        with transaction.atomic():
            return Team.objects.create(event=event, name=name)
    except IntegrityError:
        raise _name_taken(name) from None


@transaction.atomic
def join(registration, team, *, may_lead=True, extra=None) -> Team | None:
    """Put someone who has a place at the event in this team, and say which team they left for it, if any.

    extra: columns of an Excel sheet that the website has no place for, kept with them."""
    member = membership_of(registration)
    if member and member.team_id == team.pk:
        if extra and member.extra != {**member.extra, **extra}:
            member.extra = {**member.extra, **extra}
            member.save(update_fields=["extra"])
        return None
    left = leave(registration)
    leads = may_lead and not team.members.filter(is_leader=True).exists()
    try:
        with transaction.atomic():
            TeamMember.objects.create(team=team, registration=registration, is_leader=leads,
                                      extra={**(member.extra if member else {}), **(extra or {})})
    except IntegrityError:
        raise TeamError("Someone else changed this team at the same moment. Check it and try again.") from None
    return left


@transaction.atomic
def leave(registration) -> Team | None:
    """Take someone out of their team, and say which one it was, if any."""
    member = membership_of(registration)
    if member is None:
        return None
    member.delete()
    longest_there = member.team.members.order_by("pk").first()
    if member.is_leader and longest_there:
        make_leader(longest_there)
    return member.team


@transaction.atomic
def make_leader(member) -> None:
    member.team.members.filter(is_leader=True).update(is_leader=False)
    member.is_leader = True
    member.save(update_fields=["is_leader"])


@transaction.atomic
def delete_teams(teams) -> tuple[list[Team], list[Team]]:
    """(the ones that are gone, the ones that stay because judges have them). Whoever was in one keeps their place, and is in
    no team then."""
    stay = [team for team in teams if team.assignments.exists()]
    gone = [team for team in teams if team not in stay]
    for team in gone:
        Team.objects.get(pk=team.pk).delete()  # the page still names it
    return gone, stay


def drop_if_empty(team) -> bool:
    """Delete a team that nobody is in any more, unless something is recorded for it. True if it is gone."""
    if team.members.exists() or is_used(team):
        return False
    team.delete()
    return True


# --- What organisers do -------------------------------------------------------------------------


def _people(number) -> str:
    return f"{number} member{'' if number == 1 else 's'}"


@transaction.atomic
def put_in_team(event, registrations, team=None, new_name="") -> tuple[Team, list[str]]:
    """Put these people in one team, out of any other they are in: an existing team, or a new one with this name.
    Returns the team, and what the organiser should know about the teams they left."""
    registrations = list(registrations)
    if not registrations:
        raise TeamError("Tick at least one person.")
    if any(r.event_id != event.pk or not r.is_confirmed for r in registrations):
        raise TeamError("Only people who have a place at this event can be put in its teams.")
    if team is not None and clean_team_name(new_name):
        raise TeamError("Choose an existing team or type a new name, not both.")
    if team is None and not clean_team_name(new_name):
        raise TeamError("Choose a team, or type a name for a new one.")
    if team is not None and team.event_id != event.pk:
        raise TeamError("That team belongs to another event.")
    _, high = size_limits(event)
    already = set(team.members.values_list("registration", flat=True)) if team else set()
    coming = [r for r in registrations if r.pk not in already]
    if len(already) + len(coming) > high:
        if team is None:
            raise TeamError(f"Teams here have at most {_people(high)}, and you chose {len(coming)}.")
        raise TeamError(f"{team.name} has {_people(len(already))}; teams here have at most {high}, so {len(coming)} more won't fit.")
    team, notes = team or new_team(event, new_name), []
    for registration in coming:
        left = join(registration, team)
        if left and is_used(left):
            notes.append(f"{registration.person.display_name} left {left.name}, which already has judges, marks or attendance.")
    return team, notes


@transaction.atomic
def make_team(event, name, registrations) -> Team:
    """A new team with these people in it. Without any, it waits for them."""
    return put_in_team(event, registrations, new_name=name)[0] if registrations else new_team(event, name)


@transaction.atomic
def add_to_team(event, registrations, team=None, new_name="") -> Team:
    """The same for people who are in no team yet. A new team starts with as many members as a team needs here."""
    registrations = list(registrations)
    taken = next((r for r in registrations if membership_of(r)), None)
    if taken:
        raise TeamError(f"{taken.person.display_name} is already in a team.")
    low, high = size_limits(event)
    if team is None and clean_team_name(new_name) and registrations and not low <= len(registrations) <= high:
        raise TeamError(f"A new team needs {low} to {high} members; you chose {len(registrations)}.")
    return put_in_team(event, registrations, team, new_name)[0]


@transaction.atomic
def dissolve_made_up_teams(event) -> tuple[int, list[tuple[Team, str]]]:
    """How many people are now in no team, and the teams that were kept."""
    dissolve, keep = made_up_teams(event)
    for team in dissolve:
        team.delete()
    return len(dissolve), keep


# --- Rooms ----------------------------------------------------------------------------------------


@transaction.atomic
def save_room(room) -> Room:
    try:
        with transaction.atomic():
            room.save()
    except IntegrityError:
        raise TeamError("There is already a room with this number in this event.", box="name") from None
    return room


@transaction.atomic
def move_to_room(teams, room) -> None:
    """Put these teams in one room, or in none. Whether they fit there is asked first (hackathon.rooms.why_not_move)."""
    Team.objects.filter(pk__in=[team.pk for team in teams]).update(room=room)


# --- Mentors --------------------------------------------------------------------------------------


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
    called = {plain(text) for text in (person.full_name, person.email, person.contact_email, person.employee_id)} - {""}
    teams = [team for team in job.event.teams.filter(mentor=None).exclude(mentor_name="") if plain(team.mentor_name) in called]
    for team in teams:
        set_mentor(team, person)
    return teams


# --- What students do with their own team -------------------------------------------------------


def must_be_open(event) -> None:
    """Raise TeamError when students can't make teams or change them any more."""
    reason = locked_reason(event)
    if reason:
        raise TeamError(reason)


def team_they_lead(registration) -> Team:
    """The team that someone may change, because they lead it."""
    must_be_open(registration.event)
    member = membership_of(registration)
    if member is None or not member.is_leader:
        raise TeamError("Only your team's leader can change its members.")
    return member.team


def _teammate(team, registration, member_pk) -> TeamMember:
    member = team.members.filter(pk=member_pk).select_related("team", "registration__person").first()
    if member is None or member.registration_id == registration.pk:
        raise TeamError("That person isn't one of your teammates.")
    return member


@transaction.atomic
def start_team(registration, name, teammates) -> Team:
    """Someone who is in no team makes one with these teammates, who have a place too, and leads it."""
    event = registration.event
    must_be_open(event)
    if membership_of(registration):
        raise TeamError("You're already in a team.")
    low, high = size_limits(event)
    size = len(teammates) + 1
    if not low <= size <= high:
        raise TeamError(f"Teams here have {low} to {high} members, including you. This team would have {size}.")
    team = new_team(event, name)
    for place in (registration, *teammates):
        join(place, team)
    return team


@transaction.atomic
def add_teammate(registration, teammate) -> Team:
    team = team_they_lead(registration)
    _, high = size_limits(team.event)
    if team.members.count() >= high:
        raise TeamError(f"Your team already has {high} members, the most allowed here.")
    join(teammate, team)
    return team


@transaction.atomic
def remove_teammate(registration, member_pk) -> Registration:
    team = team_they_lead(registration)
    member = _teammate(team, registration, member_pk)
    low, _ = size_limits(team.event)
    if team.members.count() - 1 < low:
        raise TeamError(f"Teams here need at least {low} members. Add someone before removing a teammate.")
    leave(member.registration)
    return member.registration


@transaction.atomic
def hand_over(registration, member_pk) -> Registration:
    """The leader makes a teammate the leader."""
    member = _teammate(team_they_lead(registration), registration, member_pk)
    make_leader(member)
    return member.registration


@transaction.atomic
def leave_own_team(registration) -> Team:
    """Someone leaves their team and keeps their place at the event."""
    must_be_open(registration.event)
    team = leave(registration)
    if team is None:
        raise TeamError("You're not in a team.")
    drop_if_empty(team)
    return team


@transaction.atomic
def name_team(registration, name) -> Team:
    """The leader of a team that is only called "Team 7" gives it a name. Never a member's own name or KL ID."""
    team = team_they_lead(registration)
    if not team.has_number_name:
        raise TeamError("Your team already has a name. Ask the organisers to change it.")
    name = clean_team_name(name)
    if not name:
        raise TeamError("Type a name for your team.")
    for member in team.members.select_related("registration__person"):
        if name.lower() in {clean_team_name(v).lower() for v in (member.registration.person.full_name, member.registration.person.student_id) if v}:
            raise TeamError("Use a team name, not a person's name or KL ID.")
    clash = find_team(team.event, name)
    if clash and clash.pk != team.pk:
        raise _name_taken(name)
    team.name = name
    try:
        with transaction.atomic():
            team.save(update_fields=["name"])
    except IntegrityError:
        raise _name_taken(name) from None
    return team
