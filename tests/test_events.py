"""Kinds of event and their blocks: what an event has, and where it stands."""

from datetime import timedelta

import pytest
from django.utils import timezone

from events.blocks import BLOCKS, FIRST_KINDS, in_order, missing_from
from events.models import Event, EventKind
from events.services import ensure_kinds
from ops.models import SiteSettings

pytestmark = pytest.mark.django_db
Stage = Event.Stage


# --- Kinds and blocks -----------------------------------------------------------------------------


def test_an_event_starts_with_the_blocks_of_its_kind_and_keeps_them(make_event):
    talk, ideathon = make_event(), make_event(kind="ideathon")
    assert talk.has("pass") and not talk.has("teams")
    assert ideathon.has("judges") and not ideathon.has("rooms") and not ideathon.has("pass")
    ideathon.kind.blocks = ["signup"]
    ideathon.kind.save()
    ideathon.refresh_from_db()
    ideathon.save()
    assert ideathon.has("judges")
    with pytest.raises(ValueError):
        talk.has("cake")
    assert list(Event.objects.with_block("teams")) == [ideathon]


def test_names_are_ticked_on_lists_unless_there_are_rooms(make_event):
    assert make_event(kind="session").has_name_lists and make_event(kind="pitching").has_name_lists
    assert not make_event(kind="hackathon").has_name_lists


def test_the_first_kinds_have_what_their_blocks_need():
    assert set(EventKind.objects.filter(is_offered=True).values_list("slug", flat=True)) == {"session", "ideathon", "pitching", "hackathon"}
    for kind in FIRST_KINDS:
        assert kind["blocks"] == in_order(kind["blocks"]) and not missing_from(kind["blocks"])
        assert set(kind["blocks"]) <= set(BLOCKS)
    [(rounds, judges)] = missing_from(["rounds", "signup"])
    assert (rounds, judges) == (BLOCKS["rounds"], BLOCKS["judges"])


def test_events_of_an_older_version_get_the_blocks_of_their_kind(make_event):
    """It runs after every migrate, so also when the website comes back after a while on its older version."""
    hack = make_event(kind="hackathon")
    Event.objects.update(blocks=[])
    EventKind.objects.filter(slug="hackathon").update(blocks=["teams"])
    ensure_kinds()
    hack.refresh_from_db()
    assert hack.blocks == ["teams"] and EventKind.objects.count() == len(FIRST_KINDS)


# --- Where an event is ----------------------------------------------------------------------------


def test_the_stage_of_an_event(make_event):
    now = timezone.now()
    soon, past = now + timedelta(hours=1), now - timedelta(hours=1)
    assert make_event(status="draft").stage == Stage.DRAFT
    assert make_event(status="draft", asked_at=now).stage == Stage.WAITING
    assert make_event().stage == Stage.OPEN
    assert make_event(registration_opens_at=soon).stage == Stage.LISTED
    assert make_event(registration_enabled=False).stage == Stage.LISTED
    assert make_event(registration_closes_at=past).stage == Stage.CLOSED
    assert make_event(starts_at=past - timedelta(hours=2), ends_at=past).stage == Stage.FINISHED
    assert make_event(status="cancelled").stage == Stage.CANCELLED
    SiteSettings.objects.update_or_create(pk=1, defaults={"registration_open": False})
    assert make_event().stage == Stage.LISTED


def test_drafts_that_wait_for_a_yes_come_in_the_order_they_were_asked(make_event):
    now = timezone.now()
    later, first = [make_event(status="draft", asked_at=now - timedelta(hours=hours)) for hours in (1, 2)]
    make_event(status="draft")
    make_event(asked_at=now)  # it is on the website already
    assert list(Event.objects.waiting()) == [first, later]


def test_questions_are_asked_only_at_an_event_that_has_them(make_event):
    ideathon, session = make_event(kind="ideathon"), make_event(kind="session")
    for event in (ideathon, session):
        event.questions.create(key="why", label="Why do you come?")
        event.questions.create(key="old", label="Not asked any more", is_hidden=True)
    assert [question.key for question in ideathon.questions_asked()] == ["why"] and not session.questions_asked()
