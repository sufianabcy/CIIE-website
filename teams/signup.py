"""Signing up as a team, and bringing teammates into one. A teammate who has no place at the event yet gets one along with the
leader, and an email that says so."""

from django.db import transaction

from people.finder import find
from registrations.models import Registration
from registrations.services import RegistrationError, add_person, register

from .selectors import membership_of, size_limits
from .services import TeamError, add_teammate, must_be_open, start_team, team_they_lead

TEAMS_WORTH = 3  # one leader can give a place to as many people as this many full teams have: each of them gets an email


def _brought(leader) -> int:
    """How many people have their place, or had one, because this leader named them."""
    return leader.event.registrations.filter(created_by=leader.person, source=Registration.Source.ONLINE).exclude(person=leader.person).count()


def _place_of(leader, who, may_add) -> Registration:
    event, typed = leader.event, who.get("student_id") or who.get("email")
    match = find(student_id=who.get("student_id"), email=who.get("email"))
    if match.problem:
        raise TeamError(f"{typed}: {match.public_problem}. Ask the organisers to sort it out.")
    if match.person == leader.person:
        raise TeamError(f"{typed} is you. Name only your teammates.")
    place = event.registrations.filter(person=match.person, status=Registration.Status.CONFIRMED).first() if match.person else None
    if place is None:
        if not may_add:
            raise TeamError(f"Nobody with {typed} has a place at this event yet. They need one before they can join your team.")
        if (brought := _brought(leader)) >= TEAMS_WORTH * size_limits(event)[1]:
            raise TeamError(f"You have signed up {brought} people for this event already. {typed} can sign up on the event's page, "
                            "and then you can add them.")
        if match.person is None and not who.get("name"):
            raise TeamError(f"{typed} is new here, so give their name too.", box="name")
        try:
            place = add_person(event, match.person or who, source=Registration.Source.ONLINE, by=leader.person, tell=True).registration
        except RegistrationError as exc:
            raise TeamError(f"{typed}: {exc}") from None
    elif membership_of(place):
        raise TeamError(f"{typed} is already in a team.")  # without the name of the person behind it
    return place


@transaction.atomic
def places_of(leader, teammates, *, may_add) -> list[Registration]:
    """The places of the people that someone names as teammates, each given as {"name", "student_id", "email"}.

    may_add: whoever has no place yet gets one, as while people can sign up. Otherwise they must have one already.
    """
    places, wrong = [], {}
    for n, who in enumerate(teammates):
        try:
            place = _place_of(leader, who, may_add)
            if place in places:
                raise TeamError(f"{who.get('student_id') or who.get('email')} is someone you have named already.")
            places.append(place)
        except TeamError as exc:
            wrong[n] = exc
    if wrong:
        raise TeamError(" ".join(map(str, wrong.values())), lines=wrong)
    return places


@transaction.atomic
def register_team(event, leader, name, teammates, answers=None) -> Registration:
    """Someone signs up and starts a team with these people. Returns the leader's place."""
    registration, _ = register(event=event, person=leader, answers=answers)
    start_team(registration, name, places_of(registration, teammates, may_add=True))
    return registration


@transaction.atomic
def create_team(leader, name, teammates, *, may_add=False):
    """Someone who has a place and no team starts one with these people."""
    must_be_open(leader.event)
    return start_team(leader, name, places_of(leader, teammates, may_add=may_add))


@transaction.atomic
def bring_teammate(leader, who, *, may_add=False) -> Registration:
    """A leader adds one more person to their team."""
    team_they_lead(leader)
    [place] = places_of(leader, [who], may_add=may_add)
    add_teammate(leader, place)
    return place
