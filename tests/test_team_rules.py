"""How teams work at an event: its own rules, or the defaults."""

from datetime import timedelta

import pytest
from django.db import IntegrityError
from django.utils import timezone

from events.models import Event
from teams.models import TeamRules
from teams.selectors import locked_reason, rules_of
from teams.services import set_rules
from tests.old_portal import OldPortal, old_portal


def test_an_event_without_rules_of_its_own_goes_by_the_defaults(make_event):
    event = make_event(kind="ideathon")
    assert rules_of(event).size == "1 to 6" and locked_reason(event) == "" and not TeamRules.objects.exists()
    set_rules(event, smallest=3, largest=3)
    set_rules(event, people_make_teams=False)
    assert rules_of(event).size == "3" and locked_reason(event) == "The organisers have locked teams."
    assert rules_of(Event.objects.get()).size == "3" and TeamRules.objects.count() == 1


def test_the_largest_team_is_never_smaller_than_the_smallest(make_event):
    with pytest.raises(IntegrityError):
        set_rules(make_event(kind="ideathon"), smallest=4, largest=2)


@pytest.fixture
def old(transactional_db):
    with old_portal(OldPortal, {"events": "0011_usual_hours", "teams": "0001_teams_and_rooms"}) as portal:
        yield portal


def test_the_events_so_far_keep_their_team_sizes(old):
    kind, now = old.table("events.EventKind").get(slug="ideathon"), timezone.now()
    as_it_was = {"plain": {}, "small": {"team_size_min": 2, "team_size_max": 4}, "locked": {"students_form_teams": False},
                 "empty": {"team_size_min": 0, "team_size_max": 0}, "odd": {"team_size_min": 5, "team_size_max": 3}}
    for slug, values in as_it_was.items():
        old.table("events.Event").create(title=slug, slug=slug, kind=kind, starts_at=now, ends_at=now + timedelta(hours=1), **values)

    old.move()

    rules = {event.slug: rules_of(event) for event in Event.objects.all()}
    assert {slug: (one.size, one.people_make_teams) for slug, one in rules.items()} == {
        "plain": ("1 to 6", True), "small": ("2 to 4", True), "locked": ("1 to 6", False), "empty": ("1 to 6", True), "odd": ("5", True)}
    assert rules["plain"].pk is None  # it needs none of its own
