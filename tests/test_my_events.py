from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from access.services import give_job
from attendance.services import add_list, list_to_tick, make_links, untick
from events.models import Event
from hackathon.models import Assignment, Criterion, Round, Score
from home.cards import cards_for
from people.models import Person
from registrations.models import Registration
from registrations.services import RegistrationError, register
from teams.models import Room, Team, TeamMember
from tests.signing_up import new_team
from tests.excel import xlsx
from tests.test_team_import import choose, upload
from tests.ticking import tick_here


def test_closed_registration_refuses_students_but_not_organisers(client, make_event, make_person, admin_user):
    talk = make_event(title="Closed Talk", registration_enabled=False)
    hack = make_event(title="Closed Hack", kind="hackathon", registration_enabled=False, team_size_max=3)
    student = make_person()
    client.force_login(student)
    for event in (talk, hack):
        page = client.get(reverse("event_detail", args=[event.slug])).content.decode()
        assert "Participants are added by the organisers." in page and reverse("register", args=[event.slug]) not in page
    form = client.post(reverse("register", args=[talk.slug]), {"submit": "1"})
    assert b"Participants are added by the organisers." in form.content and not Registration.objects.filter(event=talk).exists()
    team = client.post(reverse("register", args=[hack.slug]), new_team("Rocket", ("x@example.com", "X")))
    assert b"Participants are added by the organisers." in team.content and not Team.objects.filter(event=hack).exists()
    with pytest.raises(RegistrationError):
        register(event=talk, person=student)
    # Organisers still add people: imports and the portal.
    client.force_login(admin_user)
    url = upload(client, hack, "students", xlsx([["Name", "KL ID"], ["Imported", "2300012345"]]))
    choose(client, url, {0: "name", 1: "student_id"}, action="import")
    assert Registration.objects.filter(event=hack, person__student_id="2300012345").exists()
    reg, _ = register(event=talk, person=student, source=Registration.Source.IMPORT)
    assert reg.is_confirmed


def test_registration_switch_toggles_from_the_pages(client, make_event, admin_user, make_person):
    hack = make_event(kind="hackathon")
    client.force_login(admin_user)
    client.post(reverse("event_toggle_registration", args=[hack.slug]), {"open": "0", "next": "/manage/"})
    hack.refresh_from_db()
    assert not hack.registration_enabled
    assert b"Open registration" in client.get(reverse("hackathon_dashboard", args=[hack.slug])).content
    client.force_login(make_person())
    assert client.post(reverse("event_toggle_registration", args=[hack.slug]), {"open": "1"}).status_code == 403


def test_my_events_lists_registered_and_imported_events(client, make_event, make_person):
    student = make_person()
    now = timezone.now()
    soon = make_event(title="Soon Talk", venue="C Block", starts_at=now + timedelta(days=2), ends_at=now + timedelta(days=2, hours=2))
    later_hack = make_event(title="Later Hack", kind="hackathon", starts_at=now + timedelta(days=9), ends_at=now + timedelta(days=10))
    gone = make_event(title="Old Talk", starts_at=now - timedelta(days=9), ends_at=now - timedelta(days=9) + timedelta(hours=2))
    make_event(title="Not Mine")
    register(event=soon, person=student)
    register(event=later_hack, person=student, source=Registration.Source.IMPORT)  # added by the organisers
    Registration.objects.create(event=gone, person=student)
    client.force_login(student)
    page = client.get(reverse("my_events")).content.decode()
    assert "<h1 class=\"heading-2\">My events</h1>" in page
    assert page.index("Soon Talk") < page.index("Later Hack") < page.index("Old Talk") and "Not Mine" not in page
    assert "C Block" in page and reverse("my_hackathon", args=[later_hack.slug]) in page
    for event in (soon, gone):
        assert Registration.objects.get(event=event, person=student).get_pass_url() in page
    for old in ("/me/events/", "/faculty/"):  # the addresses of the pages that became this one
        assert client.get(old)["Location"] == reverse("my_events")
    assert 'data-testid="my-jobs"' not in page  # nothing to do at events
    listing = client.get(reverse("event_list")).content.decode()
    assert "All my events" in listing and "My events" in listing


def test_student_hackathon_page_shows_rounds_status_team_and_room_only(client, make_event, make_person):
    hack = make_event(kind="hackathon")
    now = timezone.now()
    round1 = Round.objects.create(event=hack, name="Round 1", position=1, opens_at=now - timedelta(hours=1), closes_at=now + timedelta(hours=2))
    idea = Criterion.objects.create(round=round1, label="Idea", max_marks=10)
    room = Room.objects.create(event=hack, name="L502", capacity=4)
    mine = Team.objects.create(event=hack, name="Rocket", room=room, mentor_name="Prof. Mentor")
    theirs = Team.objects.create(event=hack, name="Comet", room=room)
    me = make_person(full_name="Me Student")
    mate = make_person(full_name="Mate Student")
    other = make_person(full_name="Other Team Student")
    for team, person in ((mine, me), (mine, mate), (theirs, other)):
        reg, _ = register(event=hack, person=person)
        TeamMember.objects.create(team=team, registration=reg)
    judge = give_job(hack, Person.objects.create_user(email="j@kluniversity.in", full_name="Dr. Judge"), "judge")[0]
    a = Assignment.objects.create(round=round1, faculty=judge, team=mine)
    b = Assignment.objects.create(round=round1, faculty=judge, team=theirs)
    hack.show_jury_to_students = True
    hack.save()
    client.force_login(me)
    url = reverse("my_hackathon", args=[hack.slug])
    page = client.get(url).content.decode()
    assert "Round 1" in page and "Pending" in page and "Rocket" in page and "Mate Student" in page and "L502" in page
    for hidden in ("Prof. Mentor", "Dr. Judge", "Comet", "Other Team Student"):
        assert hidden not in page, hidden
    for assignment, mark in ((a, "6.25"), (b, "9.75")):
        Score.objects.create(assignment=assignment, criterion=idea, marks=Decimal(mark))
        assignment.submitted_at = now
        assignment.save()
    page = client.get(url).content.decode()
    assert "Marking done" in page and "6.25" not in page and "9.75" not in page
    round1.release_marks_at = now - timedelta(minutes=1)
    round1.save()
    page = client.get(url).content.decode()
    assert "6.25" in page and "9.75" not in page


# --- What someone's jobs ask of them: the cards at the top ------------------------------------------


@pytest.fixture
def on(make_event):
    """An event that is going on: it started an hour ago and ends in three."""

    def make(**extra):
        now = timezone.now()
        return make_event(**{"starts_at": now - timedelta(hours=1), "ends_at": now + timedelta(hours=3), **extra})

    return make


def said(person):
    """Each card in short: what it asks, at which event, and whether it waits for them now."""
    return [(card.title, card.event.title, card.now) for card in cards_for(person)]


def test_a_judge_sees_how_many_teams_are_left_to_mark(client, on, make_person):
    hack, now = on(title="Hack", kind="hackathon"), timezone.now()
    judge, _ = give_job(hack, make_person(kind="faculty"), "judge")
    card, = cards_for(judge.person)
    assert (card.note, card.button, card.now) == ("The organisers still have to give you teams.", "See my teams", False)

    first = Round.objects.create(event=hack, name="Idea", position=1, opens_at=now - timedelta(hours=1), closes_at=now + timedelta(days=1))
    second = Round.objects.create(event=hack, name="Final", position=2, opens_at=now + timedelta(days=2))
    room = Room.objects.create(event=hack, name="L502")
    teams = [Team.objects.create(event=hack, name=name, room=room) for name in ("Rocket", "Comet")]
    mine = [Assignment.objects.create(round=first, faculty=judge, team=team) for team in teams]
    Assignment.objects.create(round=second, faculty=judge, team=teams[0])
    Assignment.objects.filter(pk=mine[0].pk).update(submitted_at=now)
    card, = cards_for(judge.person)
    assert (card.note, card.done, card.total, card.button, card.now) == ("Idea · L502", 1, 2, "Give marks", True)
    assert card.state.startswith("Open until tomorrow, ")
    client.force_login(judge.person)
    page = client.get(reverse("my_events")).content.decode()
    assert "1 of 2 teams marked" in page and f'href="{reverse("hackathon_judge_event", args=[hack.slug])}"' in page
    assert "No events yet" not in page

    # All marked: nothing waits. Closed: the next round. After the event: only something to look back at.
    Assignment.objects.filter(pk=mine[1].pk).update(submitted_at=now)
    card, = cards_for(judge.person)
    assert (card.done, card.total, card.button, card.now) == (2, 2, "See my teams", False)
    Round.objects.filter(pk=first.pk).update(closes_at=now - timedelta(minutes=1))
    card, = cards_for(judge.person)
    assert card.note == "Final · L502" and card.state.startswith("Opens ") and not card.over
    Round.objects.filter(pk=second.pk).update(opens_at=now - timedelta(hours=2), closes_at=now - timedelta(hours=1))
    Event.objects.filter(pk=hack.pk).update(ends_at=now - timedelta(minutes=5))
    card, = cards_for(judge.person)
    assert card.note == "Final · L502" and card.state == "Closed" and card.over
    page = client.get(reverse("my_events")).content.decode()
    assert "Past and cancelled" in page and "See my teams" in page and 'data-testid="my-jobs"' not in page


def test_a_volunteer_ticks_names_while_the_event_is_on(on, make_event, make_person):
    talk, later = on(title="Talk", venue="C Block"), make_event(title="Later")
    volunteer = make_person()
    row, _ = give_job(talk, volunteer, "volunteer")
    give_job(later, volunteer, "volunteer")
    came, left, _ = [register(event=talk, person=make_person())[0] for _ in range(3)]
    register(event=later, person=make_person())
    for registration in (came, left):
        tick_here(registration, by=volunteer)
    untick(list_to_tick(talk), left, by=volunteer, why="Wrong person")
    assert said(volunteer) == [("Tick names", "Talk", True), ("Tick names", "Later", False)]
    card = cards_for(volunteer)[0]
    assert (card.done, card.total, card.note, card.url) == (1, 3, "C Block", reverse("door", args=[talk.slug]))
    assert card.state.startswith("today, ") or timezone.localtime(talk.starts_at).date() != timezone.localdate()
    add_list(talk, "After lunch", timezone.now(), by=volunteer)  # with more lists the card is about the one for now
    card = cards_for(volunteer)[0]
    assert (card.done, card.total, card.note) == (0, 3, "After lunch · C Block")
    row.parts = []
    row.save()
    assert said(volunteer) == [("Tick names", "Later", False)]
    Event.objects.filter(pk=later.pk).update(starts_at=timezone.now() - timedelta(days=2), ends_at=timezone.now() - timedelta(days=1))
    assert said(volunteer) == []


def test_a_volunteer_at_a_hackathon_sees_their_rooms_and_the_attendance_that_is_open(on, make_person, admin_user):
    hack, now = on(title="Hack", kind="hackathon"), timezone.now()
    rooms = [Room.objects.create(event=hack, name=f"L50{n}") for n in range(5)]
    volunteer = make_person()
    row, _ = give_job(hack, volunteer, "volunteer")
    assert cards_for(volunteer)[0].note == "An organiser still has to give you rooms."
    row.rooms.set(rooms[:2])
    lists = make_links(hack, rooms, "Morning", now - timedelta(minutes=1), 60, by=admin_user)
    make_links(hack, rooms[:1], "Evening", now + timedelta(hours=5), 60, by=admin_user)
    cards = cards_for(volunteer)
    assert [(card.title, card.note, card.now) for card in cards] == [
        ("Take attendance", "L500 · Morning", True), ("Take attendance", "L501 · Morning", True), ("Look after my rooms", "L500, L501", False)]
    assert cards[0].url == reverse("attendance_take", args=[lists[0].token])
    row.rooms.clear()  # without rooms they may use any link: one card opens the list of them
    cards = cards_for(volunteer)
    today = reverse("hackathon_volunteer_today", args=[hack.slug])
    assert [(card.title, card.note, card.url) for card in cards] == [
        ("Take attendance", "5 classrooms", today), ("Look after my rooms", "An organiser still has to give you rooms.", today)]


def test_organisers_and_admins_see_the_next_events_they_run(client, on, make_event, make_person, admin_user):
    now = timezone.now()
    organiser = make_person()
    in_days = [make_event(title=f"In {days} days", starts_at=now + timedelta(days=days), ends_at=now + timedelta(days=days, hours=2)) for days in (4, 3, 2)]
    going_on, others = on(title="Going on", kind="hackathon"), on(title="Someone else's")
    called_off = make_event(title="Called off", status=Event.Status.CANCELLED, starts_at=now + timedelta(days=1), ends_at=now + timedelta(days=1, hours=2))
    done = make_event(title="Done", starts_at=now - timedelta(days=2), ends_at=now - timedelta(days=1))
    for event in (*in_days, going_on, called_off, done):
        give_job(event, organiser, "organiser")
    register(event=going_on, person=make_person())
    Event.objects.filter(pk=in_days[2].pk).update(status=Event.Status.DRAFT)
    assert said(organiser) == [("Run the event", "Going on", True), ("Run the event", "In 2 days", False), ("Run the event", "In 3 days", False)]
    first, draft, normal = cards_for(organiser)
    assert (first.url, first.note) == (reverse("event_home", args=[going_on.slug]), "1 signed up")
    assert draft.note == "Draft, not on the website yet · 0 signed up"
    client.force_login(organiser)
    page = client.get(reverse("my_events")).content.decode()
    assert reverse("event_home", args=[normal.event.slug]) in page and "All the events you run" in page
    assert reverse("event_new") not in page  # only admins, and whoever is on the list, start events
    assert {title for _, title, _ in said(admin_user)} == {"Going on", others.title, "In 2 days"}  # every event, without a job there
    # A day without events still leads to the ones behind them.
    Event.objects.update(starts_at=now - timedelta(days=3), ends_at=now - timedelta(days=2))
    assert said(organiser) == [] and "All the events you run" in client.get(reverse("my_events")).content.decode()


def test_someone_with_nothing_at_all_is_shown_what_they_could_join(client, make_event, make_person):
    make_event(title="Open Talk")
    client.force_login(make_person())
    page = client.get(reverse("my_events")).content.decode()
    assert "No events yet" in page and "Open Talk" in page and reverse("faculty_register") in page
    client.force_login(make_person(kind="faculty"))
    page = client.get(reverse("my_events")).content.decode()
    assert "When the organisers make you a judge" in page and reverse("faculty_register") not in page
