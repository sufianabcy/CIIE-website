"""The scanner at the door of an event with a pass. It ticks the same list of names that can be ticked by hand (test_who_came.py)."""

import pytest
from django.urls import reverse
from django.utils import timezone

from access.services import change_job, give_job
from attendance.models import Presence
from attendance.services import add_list, add_someone, list_to_tick, untick
from checkin.models import ScanLog
from checkin.services import scan
from people.finder import find_or_create
from people.models import Person
from registrations.models import Registration
from registrations.services import cancel, register
from tests.reading import words

How, Outcome = Presence.How, ScanLog.Outcome


@pytest.fixture
def on(event):
    """The list that is ticked at the door."""
    return list_to_tick(event)


@pytest.fixture
def registered(event, make_person):
    registration, _ = register(event=event, person=make_person(full_name="Asha Rao", student_id="2300031234"))
    return registration


def test_scan_checks_in_then_says_already(event, on, registered, organiser):
    first = scan(on, registered.pass_code_display.lower(), by=organiser, gate="Gate 1")
    assert first.outcome == Outcome.CHECKED_IN and registered.came
    second = scan(on, registered.pass_code, by=organiser, gate="Gate 2")
    assert second.outcome == Outcome.ALREADY
    assert (second.presence.gate, second.presence.how) == ("Gate 1", How.SCAN)
    assert ScanLog.objects.filter(event=event).count() == 2


def test_wrong_event_and_unknown_codes(on, make_event, make_person, organiser):
    elsewhere, _ = register(event=make_event(title="Other"), person=make_person())
    assert scan(on, elsewhere.pass_code, by=organiser).outcome == Outcome.WRONG_EVENT
    assert scan(on, "ZZZZZZZZ", by=organiser).outcome == Outcome.NOT_FOUND


def test_a_pass_that_was_given_back(on, registered, organiser):
    cancel(registered, by=registered.person)
    result = scan(on, registered.pass_code, by=organiser)
    assert (result.outcome, result.message) == (Outcome.CANCELLED, "This registration was cancelled.") and not Presence.objects.exists()


def test_search_by_name_and_kl_id(on, registered, organiser):
    assert scan(on, "asha", by=organiser).matches == [registered]
    assert scan(on, "2300031234", by=organiser).matches == [registered]
    assert scan(on, "nobody here", by=organiser).outcome == Outcome.NOT_FOUND


def test_undo_is_recorded_and_allows_a_new_scan(client, event, on, registered, organiser):
    presence = scan(on, registered.pass_code, by=organiser).presence
    client.force_login(organiser)
    page = client.post(reverse("door_undo", args=[event.slug, presence.pk])).content.decode()
    assert "Asha Rao" in page and not Registration.objects.get(pk=registered.pk).came
    assert scan(on, registered.pass_code, by=organiser).outcome == Outcome.CHECKED_IN
    history = Presence.pgh_event_model.objects.order_by("pgh_id").values_list("is_here", "note")
    assert list(history) == [(True, ""), (False, "Undone at the door"), (True, "")]


def test_a_walk_in_gets_an_account_a_place_and_a_labelled_tick(event, on, organiser):
    presence, is_new = add_someone(on, name="Ravi Kumar", kl_id="2300099999", phone="9876500000", how=How.WALK_IN, by=organiser, gate="Gate 1")
    registration = presence.registration
    assert is_new and (presence.how, presence.gate) == (How.WALK_IN, "Gate 1")
    assert registration.source == Registration.Source.WALK_IN and registration.person.email == "2300099999@kluniversity.in"
    event.refresh_from_db()
    assert event.seats_taken == 0
    says_they_signed_up, _ = add_someone(on, name="Meera", kl_id="2300088888", how=How.MANUAL_ADD, by=organiser)
    assert says_they_signed_up.how == How.MANUAL_ADD and says_they_signed_up.registration.source == Registration.Source.MANUAL


def test_adding_someone_finds_people_already_here_by_any_email_or_id(client, event, on, make_person, organiser):
    asha = find_or_create(name="Asha Rao", student_id="2300012345", email="asha@gmail.com").person  # from a student sheet
    mia = make_person(full_name="Mia Das", email="mia@gmail.com", student_id="2300077777")
    kavya = make_person(full_name="Dr. Kavya", email="kavya@gmail.com", employee_id="KLF100", kind="faculty")
    people = Person.objects.count()
    client.force_login(organiser)
    url = reverse("who_came_add", args=[event.slug, on.pk])
    assert 'name="kind"' in client.get(url).content.decode()  # someone new, or a pass that won't scan
    for typed, person in (("asha@gmail.com", asha), ("2300077777@kluniversity.in", mia), ("klf100", kavya)):
        page = client.post(url, {"kind": "walk_in", "name": "As Typed", "kl_id_or_email": typed, "phone": ""}, follow=True).content.decode()
        assert f"{person.full_name} is on the list and has a tick." in page
        assert Registration.objects.filter(event=event, person=person).exists()
    assert Person.objects.count() == people
    assert scan(on, "asha@gmail.com", by=organiser).matches == [Registration.objects.get(event=event, person=asha)]
    # An address written down for two people: the page asks for an ID, tells nobody's name, and keeps what was typed.
    for person in (mia, kavya):
        Person.objects.filter(pk=person.pk).update(contact_email="shared@gmail.com")
    page = client.post(url, {"kind": "walk_in", "name": "One Of Them", "kl_id_or_email": "shared@gmail.com", "phone": ""}).content.decode()
    assert "More than one person has this email, so an ID is needed too." in page and 'value="One Of Them"' in page
    assert "Mia" not in page and Person.objects.count() == people
    # An ID nobody has that can't be a KL ID would make an account its owner could never sign in to.
    page = client.post(url, {"kind": "walk_in", "name": "Dr. New", "kl_id_or_email": "KLF900", "phone": ""}).content.decode()
    assert "Enter their KL ID or an email address." in page and Person.objects.count() == people


def test_the_scanner_and_the_list_of_names_are_two_ways_to_the_same_ticks(client, event, on, registered, organiser):
    client.force_login(organiser)
    scan(on, registered.pass_code, by=organiser)
    names, door = reverse("who_came", args=[event.slug]), reverse("door", args=[event.slug])
    page = client.get(names).content.decode()
    assert "1 of 1 are here" in words(page) and door in page
    page = client.get(door).content.decode()
    assert names in page and "door.js" in page
    # Without the pass there is nothing to scan: the door leads to the list.
    event.blocks = [block for block in event.blocks if block != "pass"]
    event.save()
    for name in ("door", "door_counts"):
        assert client.get(reverse(name, args=[event.slug]))["Location"] == names
    assert door not in client.get(names).content.decode()


def test_with_more_lists_the_scanner_ticks_the_one_for_now(client, event, on, registered, organiser):
    client.force_login(organiser)
    client.post(reverse("door_scan", args=[event.slug]), {"q": registered.pass_code, "gate": "Gate 3"})
    second = add_list(event, "After lunch", timezone.now(), by=organiser)
    assert "After lunch" in client.get(reverse("door", args=[event.slug])).content.decode()
    page = client.post(reverse("door_scan", args=[event.slug]), {"q": registered.pass_code}).content.decode()
    assert "Checked in" in page and "After lunch" in page and [presence.gate for presence in registered.presences.all()] == ["Gate 3", "Gate 3"]
    assert second.presences.get().registration == registered


def test_door_screen_needs_door_rights(client, event, registered, make_person, organiser):
    stranger = make_person()
    client.force_login(stranger)
    assert client.get(reverse("door", args=[event.slug])).status_code == 403
    client.force_login(organiser)
    assert client.get(reverse("door", args=[event.slug])).status_code == 200
    response = client.post(reverse("door_scan", args=[event.slug]), {"q": registered.pass_code, "gate": "Gate 3"})
    assert b"Checked in" in response.content
    assert b"Asha Rao" in response.content


def test_a_volunteer_checks_people_in_and_sees_no_counts(client, event, registered, make_person):
    row, _ = give_job(event, make_person(), "volunteer")
    client.force_login(row.person)
    door = reverse("door", args=[event.slug])
    assert reverse("door_counts", args=[event.slug]) not in client.get(door).content.decode()
    assert b"Asha Rao" in client.post(reverse("door_scan", args=[event.slug]), {"q": registered.pass_code}).content
    for name in ("door_counts", "who_came_print"):
        assert client.get(reverse(name, args=[event.slug])).status_code == 403
    change_job(row, is_active=False)
    assert client.get(door).status_code == 403


def test_the_counts_for_organisers(client, event, on, registered, make_person, organiser):
    ravi = register(event=event, person=make_person(full_name="Ravi Kumar"))[0]
    scan(on, registered.pass_code, by=organiser, gate="Gate 1")
    scan(on, "ZZZZZZZZ", by=organiser, gate="Gate 1")
    add_someone(on, name="Meera", kl_id="2300088888", by=organiser)
    scan(on, ravi.pass_code, by=organiser)
    untick(on, ravi, by=organiser)
    client.force_login(organiser)
    counts = client.get(reverse("door_counts", args=[event.slug])).context["c"]
    assert (counts["registered"], counts["here"], counts["undone"], counts["problems_last_hour"]) == (2, 2, 1, 1)
    assert sorted(counts["by_how"]) == [("Scanned", 1), ("Walk-in", 1)]
    assert {row["gate"]: row["n"] for row in counts["by_gate"]} == {"Gate 1": 1, "": 1}
