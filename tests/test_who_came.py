"""Who came: the list of names where whoever comes gets a tick, more lists for days and rounds, and what is made of the ticks
afterwards. Attendance in classrooms is in test_attendance.py."""

import json
from datetime import timedelta
from io import BytesIO

import pytest
from django.contrib.messages import get_messages
from django.db import DatabaseError, IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from access.services import change_job, give_job
from attendance.models import AttendanceList, Presence
from attendance.selectors import groups_on, list_now, lists_of, noted_about, people_on
from attendance.services import AttendanceError, add_list, list_to_tick, note, one_for_each_day, one_for_each_round, remove_list, rename_list, untick
from events.selectors import report_numbers, with_counts
from events.models import Event
from hackathon.models import Round, RoundOutcome
from home.exports import build_export
from people.models import Person
from registrations.models import Registration
from registrations.services import RegistrationError, cancel, register
from teams.models import Team, TeamMember
from tests.reading import words

pytestmark = pytest.mark.django_db
How = Presence.How
HTMX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def come(make_person):
    """Someone with a place at an event, and in a team there: come(event, "Asha Rao", team)."""

    def make(event, name, team=None, **details):
        registration, _ = register(event=event, person=make_person(full_name=name, **details))
        if team:
            TeamMember.objects.create(team=team, registration=registration)
        return registration

    return make


@pytest.fixture
def session(make_event, organiser):
    event = make_event(kind="session", title="Git in two hours")
    give_job(event, organiser, "organiser")
    return event


@pytest.fixture
def ideathon(make_event, organiser):
    event = make_event(kind="ideathon", title="Idea Sprint")
    give_job(event, organiser, "organiser")
    return event


@pytest.fixture
def two_days(make_event, organiser):
    """An event that began yesterday morning and ends tonight."""
    now = timezone.localtime()
    event = make_event(kind="ideathon", title="Weekend Sprint", starts_at=now.replace(hour=0, minute=5) - timedelta(days=1),
                       ends_at=now.replace(hour=23, minute=59))
    give_job(event, organiser, "organiser")
    return event


@pytest.fixture
def volunteer(client, session, ideathon, make_person):
    """Helps at both events, and is signed in."""
    person = make_person(full_name="Vikram Volunteer")
    for event in (session, ideathon):
        give_job(event, person, "volunteer")
    client.force_login(person)
    return person


def page_of(client, event) -> str:
    return client.get(reverse("who_came", args=[event.slug])).content.decode()


def tick(client, place, here="1", on=None, **extra):
    on = on or list_to_tick(place.event)
    return client.post(reverse("tick_name", args=[place.event.slug, on.pk, place.pk]), {"here": here}, **extra)


def names_on(on) -> list[str]:
    return [place.person.full_name for group in groups_on(on) for place in group.people]


def came(place) -> bool:
    return Registration.objects.get(pk=place.pk).came


def said(response) -> str:
    """The last message."""
    return [str(message) for message in get_messages(response.wsgi_request)][-1]


def rows_of(event, kind, by, sheet=0) -> list[dict]:
    rows = list(load_workbook(BytesIO(build_export(event, kind, by)[1])).worksheets[sheet].iter_rows(values_only=True))
    return [dict(zip(rows[0], row)) for row in rows[1:]]


# --- The page ---------------------------------------------------------------------------------------


def test_everyone_with_a_place_is_on_the_list_by_name(client, session, volunteer, come):
    zoya = come(session, "Zoya Khan", student_id="2300011111", phone="9811111111", email="zoya@gmail.com")
    come(session, "asha rao", institution="Loyola College")
    gone = come(session, "Gone Again")
    cancel(gone, by=gone.person)
    tick(client, zoya)
    page = page_of(client, session)
    [group] = groups_on(list_to_tick(session))
    assert group.team is None and [place.person.full_name for place in group.people] == ["asha rao", "Zoya Khan"]
    assert "Gone Again" not in page and "1 of 2 are here" in words(page)
    assert "Loyola College" in page and "2300011111" in page  # who is who, when two people have the same name
    assert "zoya@gmail.com" not in page and "9811111111" not in page  # a volunteer needs neither
    assert "Vikram Volunteer" in page  # who ticked Zoya
    assert "Not in a team" not in page and "All here" not in page


def test_teams_stand_together(client, ideathon, volunteer, come):
    second = Team.objects.create(event=ideathon, name="Comet", number="10")
    first = Team.objects.create(event=ideathon, name="Rocket", number="2")
    come(ideathon, "Alone")
    for name, team in (("Meera", second), ("Ravi", first), ("Asha", first)):
        come(ideathon, name, team)
    groups = groups_on(list_to_tick(ideathon))
    assert [(group.team, [place.person.full_name for place in group.people]) for group in groups] == [
        (first, ["Asha", "Ravi"]), (second, ["Meera"]), (None, ["Alone"])]
    page = page_of(client, ideathon)
    assert page.index("Rocket") < page.index("Comet") < page.index("Not in a team")
    assert page.count("All here") == 2  # one for each team, none for whoever is in no team


def test_nobody_on_the_list_yet(client, session, volunteer):
    page = page_of(client, session)
    assert "Nobody is on the list yet" in page and reverse("who_came_add", args=[session.slug, list_to_tick(session).pk]) in page


def test_a_long_list_asks_the_database_no_more_than_a_short_one(client, ideathon, volunteer, come, django_assert_max_num_queries):
    def asked():
        with django_assert_max_num_queries(100) as queries:
            page_of(client, ideathon)
        return len(queries)

    places = [come(ideathon, f"First {n}", Team.objects.create(event=ideathon, name=f"Team {n}")) for n in range(2)]
    tick(client, places[0])
    few = asked()
    for n in range(2, 12):
        tick(client, come(ideathon, f"Later {n}", Team.objects.create(event=ideathon, name=f"Team {n}")))
    assert asked() <= few


def test_a_volunteer_sees_nothing_of_the_organisers(client, session, volunteer, organiser):
    on = list_to_tick(session)
    theirs = [reverse("who_came_print", args=[session.slug, on.pk]), reverse("name_lists", args=[session.slug]),
              reverse("event_export", args=[session.slug, "attendance"])]
    page = page_of(client, session)
    assert not any(address in page for address in theirs)
    assert {client.get(address).status_code for address in theirs} == {403}
    client.force_login(organiser)
    page = page_of(client, session)
    assert all(address in page for address in theirs)
    assert {client.get(address).status_code for address in theirs} == {200}


# --- A tick -----------------------------------------------------------------------------------------


def test_a_tick_says_who_when_and_how(client, session, volunteer, come):
    asha = come(session, "Asha Rao")
    answer = tick(client, asha)
    on = AttendanceList.objects.get()
    assert answer.status_code == 302 and answer["Location"] == f"{reverse('who_came_on', args=[session.slug, on.pk])}#name-{asha.pk}"
    presence = Presence.objects.get()
    assert (presence.list, presence.registration, presence.is_here, presence.how, presence.by) == (on, asha, True, How.LIST, volunteer)


def test_two_volunteers_who_tick_the_same_name_dont_undo_each_other(client, session, volunteer, come, make_person):
    asha = come(session, "Asha Rao")
    tick(client, asha)
    another = make_person()
    give_job(session, another, "volunteer")
    client.force_login(another)
    tick(client, asha)  # their page still shows her without a tick
    assert came(asha) and Presence.objects.get().by == volunteer  # who was first
    for _ in range(2):
        tick(client, asha, here="0")
    assert not came(asha) and Presence.objects.get().by == another
    tick(client, asha)
    history = Presence.pgh_event_model.objects.order_by("pgh_id").values_list("is_here", "by")
    assert list(history) == [(True, volunteer.pk), (False, another.pk), (True, another.pk)]


def test_nobody_is_noted_as_missing_on_a_list_of_names(client, session, volunteer, come):
    tick(client, come(session, "Asha Rao"), here="0")
    assert not Presence.objects.exists()


def test_a_tick_is_never_deleted_and_there_is_one_for_each_person(session, organiser, come):
    asha, on = come(session, "Asha Rao"), list_to_tick(session)
    presence, _ = note(on, asha, True, by=organiser)
    with pytest.raises(DatabaseError), transaction.atomic():
        presence.delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        Presence.objects.create(list=on, registration=asha, is_here=True, how=How.SCAN, by=organiser)


def test_only_what_changed_comes_back_to_the_page(client, ideathon, volunteer, come):
    team = Team.objects.create(event=ideathon, name="Rocket")
    asha, ravi, alone = come(ideathon, "Asha", team), come(ideathon, "Ravi", team), come(ideathon, "Alone")
    said = tick(client, asha, **HTMX).content.decode()
    assert f'id="name-{asha.pk}"' in said and 'aria-pressed="true"' in said and "Ravi" not in said
    assert "1 of 2" in words(said) and "1 of 3 are here" in words(said) and "All here" in said
    assert 'aria-pressed="false"' in tick(client, asha, here="0", **HTMX).content.decode()
    said = tick(client, alone, **HTMX).content.decode()
    assert "1 of 3 are here" in words(said) and "head-" not in said  # they have no team whose number changes
    tick(client, asha)
    said = tick(client, ravi, **HTMX).content.decode()
    assert "2 of 2" in words(said) and "All here" not in said


def test_a_whole_team_at_once(client, ideathon, volunteer, come):
    team, other = (Team.objects.create(event=ideathon, name=name) for name in ("Rocket", "Comet"))
    asha, ravi, meera = come(ideathon, "Asha", team), come(ideathon, "Ravi", team), come(ideathon, "Meera", other)
    tick(client, asha)
    on = list_to_tick(ideathon)
    address = reverse("tick_team", args=[ideathon.slug, on.pk, team.pk])
    page = client.post(address, **HTMX).content.decode()
    assert "2 of 2" in words(page) and "2 of 3 are here" in words(page)
    assert came(asha) and came(ravi) and not came(meera) and Presence.objects.count() == 2
    assert client.post(address)["Location"] == f"{on.get_absolute_url()}#team-{team.pk}"


def test_someone_whose_place_is_gone_gets_no_tick(client, session, volunteer, come):
    """They cancelled while the page was open: the list is shown again, without them, and says why."""
    asha = come(session, "Asha Rao")
    cancel(asha, by=asha.person)
    answer = tick(client, asha, **HTMX)
    assert answer.status_code == 200 and answer["HX-Refresh"] == "true" and not answer.content and not Presence.objects.exists()
    assert "Asha Rao has no place at this event any more." in page_of(client, session)


def test_only_who_takes_attendance_at_this_event_ticks(client, session, ideathon, volunteer, come, make_person):
    asha, row = come(session, "Asha Rao"), session.jobs.volunteers().get()
    here, elsewhere = list_to_tick(session), list_to_tick(ideathon)
    for event, on in ((ideathon, elsewhere), (session, elsewhere)):  # she is at another event, or the list is another event's
        assert client.post(reverse("tick_name", args=[event.slug, on.pk, asha.pk]), {"here": "1"}).status_code == 404
    change_job(row, is_active=False)
    assert tick(client, asha).status_code == 403 and client.get(here.get_absolute_url()).status_code == 403
    for person in (asha.person, make_person()):
        client.force_login(person)
        assert tick(client, asha).status_code == 403
    assert client.get(reverse("tick_name", args=[session.slug, here.pk, asha.pk])).status_code == 405
    assert not Presence.objects.exists()


def test_who_was_signed_out_goes_to_the_sign_in_page_as_a_whole(client, session, volunteer, come):
    """And doesn't get that page in place of a name."""
    asha = come(session, "Asha Rao")
    client.logout()
    answer = tick(client, asha, **HTMX)
    assert answer.status_code == 204 and answer["HX-Refresh"] == "true" and not answer.content
    assert reverse("signin") in client.get(reverse("who_came", args=[session.slug]))["Location"]


# --- Ticks that waited on a phone without a connection ----------------------------------------------


def later(client, on, *ticks):
    """What the page sends once the connection is back: (a place, 1 or 0, how many seconds ago)."""
    return client.post(reverse("tick_later", args=[on.event.slug, on.pk]), {"ticks": ",".join(f"{place.pk}:{here}:{ago}" for place, here, ago in ticks)})


def refused(answer) -> list[str]:
    assert answer.status_code == 204
    return json.loads(answer["HX-Trigger"])["ticks-sent"]["refused"]


def test_ticks_that_waited_have_the_time_they_were_made(client, session, volunteer, come):
    asha, bala, chitra = (come(session, name) for name in ("Asha Rao", "Bala Iyer", "Chitra Das"))
    on, now = list_to_tick(session), timezone.now()
    note(on, chitra, True, by=volunteer, at=now - timedelta(hours=1))
    assert refused(later(client, on, (asha, 1, 600), (bala, 1, 30), (chitra, 0, 60))) == []
    minutes_ago = {row.registration: (row.is_here, round((timezone.now() - row.at).total_seconds() / 30) / 2) for row in on.presences.all()}
    assert minutes_ago == {asha: (True, 10), bala: (True, 0.5), chitra: (False, 1)}
    assert {row.by for row in on.presences.all()} == {volunteer}


def test_what_was_said_later_than_a_tick_that_waited_stands(client, session, volunteer, organiser, come):
    asha, bala = come(session, "Asha Rao"), come(session, "Bala Iyer")
    on, now = list_to_tick(session), timezone.now()
    note(on, asha, True, by=organiser, at=now - timedelta(minutes=20))
    untick(on, asha, by=organiser, at=now - timedelta(minutes=5))  # the wrong Asha
    note(on, bala, True, by=organiser, at=now - timedelta(minutes=5))
    later(client, on, (asha, 1, 600), (bala, 0, 600))
    assert not came(asha) and came(bala)
    later(client, on, (asha, 1, 10), (bala, 1, 10))
    assert came(asha) and on.presences.get(registration=bala).by == organiser  # who was first


def test_a_tick_that_waited_too_long_says_so(client, session, volunteer, come):
    asha, bala = come(session, "Asha Rao"), come(session, "Bala Iyer")
    cancel(asha, by=asha.person)
    on = list_to_tick(session)
    assert refused(later(client, on, (asha, 1, 60), (bala, 1, 60))) == ["Asha Rao has no place at this event any more."]
    assert not came(asha) and came(bala)


def test_only_ticks_for_this_list_are_taken(client, session, ideathon, volunteer, come, make_person):
    on, elsewhere = list_to_tick(session), come(ideathon, "Somebody Else")
    assert refused(later(client, on, (elsewhere, 1, 5))) == [] and not Presence.objects.exists()
    address = reverse("tick_later", args=[session.slug, on.pk])
    for typed in ("", "1", "1:1", "a:b:c", "1:1:1:1"):
        assert client.post(address, {"ticks": typed}).status_code == 400
    assert client.get(address).status_code == 405
    client.force_login(make_person())
    assert later(client, on, (come(session, "Asha Rao"), 1, 5)).status_code == 403 and not Presence.objects.exists()


# --- Someone who isn't on the list ------------------------------------------------------------------


def test_someone_new_goes_on_the_list_with_a_tick(client, session, volunteer, come):
    here, on = come(session, "Asha Rao", student_id="2300012345"), list_to_tick(session)
    address = reverse("who_came_add", args=[session.slug, on.pk])
    page = client.get(address).content.decode()
    assert "Add someone who came" in page and "scan" not in page and 'name="kind"' not in page  # there is no pass that could fail
    answer = client.post(address, {"name": "Ravi Kumar", "kl_id_or_email": "2300099999", "phone": ""})
    assert answer["Location"] == address and "Ravi Kumar is on the list and has a tick." in client.get(address).content.decode()
    ravi = Registration.objects.get(event=session, person__student_id="2300099999")
    assert ravi.source == Registration.Source.WALK_IN and ravi.presences.get().how == How.WALK_IN

    # Someone who was on the list and only not found: an ordinary tick, and no need for a name.
    client.post(address, {"name": "", "kl_id_or_email": "2300012345", "phone": ""})
    assert here.presences.get().how == How.LIST and Person.objects.filter(student_id="2300012345").count() == 1
    assert report_numbers(session)["how"] == [("Ticked on the list", 1), ("Walk-in", 1)]
    client.post(address, {"name": "", "kl_id_or_email": "2300012345", "phone": ""})
    assert "Asha Rao had a tick already." in client.get(address).content.decode()


def test_an_id_that_nobody_on_the_list_has_leads_to_the_page_that_adds_them(client, session, volunteer, make_person):
    ravi, on = make_person(full_name="Ravi Kumar", student_id="2300099999"), list_to_tick(session)
    address = f"{reverse('who_came_add', args=[session.slug, on.pk])}?id=2300099999"
    assert 'value="2300099999"' in client.get(address).content.decode()
    answer = client.post(address, {"name": "", "kl_id_or_email": "2300099999", "phone": ""})  # known here already, so no name
    assert answer["Location"] == on.get_absolute_url() and ravi.registrations.get(event=session).came


def test_what_was_typed_stays_when_someone_cant_be_added(client, session, volunteer, make_event, make_person):
    address = reverse("who_came_add", args=[session.slug, list_to_tick(session).pk])
    page = client.post(address, {"name": "", "kl_id_or_email": "2300077777", "phone": "98765"}).content.decode()
    assert "They are new here, so type their name too." in page and 'value="98765"' in page
    page = client.post(address, {"name": "Dr. New", "kl_id_or_email": "KLF900", "phone": ""}).content.decode()
    assert "Enter their KL ID or an email address." in page and 'value="Dr. New"' in page
    page = client.post(address, {"name": "Mia", "kl_id_or_email": "mia@", "phone": ""}).content.decode()
    assert "Enter a KL ID or a valid email address." in page
    assert not session.registrations.exists() and not Presence.objects.exists()


# --- More than one list -----------------------------------------------------------------------------


def test_an_event_has_one_list_without_a_name_until_someone_wants_more(client, session, organiser):
    client.force_login(organiser)
    page = page_of(client, session)
    [on] = lists_of(session)
    assert (on.name, on.label) == ("", "The whole event") and "list-tabs" not in page
    page_of(client, session)
    assert lists_of(session) == [on]
    with pytest.raises(IntegrityError), transaction.atomic():
        AttendanceList.objects.create(event=session)


def test_a_list_for_each_day(client, two_days, organiser, come):
    asha, ravi = come(two_days, "Asha Rao"), come(two_days, "Ravi Kumar")
    note(list_to_tick(two_days), asha, True, by=organiser)
    Presence.objects.update(at=timezone.now() - timedelta(days=1))  # she was ticked yesterday
    client.force_login(organiser)
    address = reverse("name_lists", args=[two_days.slug])
    assert "One for each day" in client.get(address).content.decode()
    client.post(reverse("name_lists_for_all", args=[two_days.slug]), {"of": "days"})
    first, second = lists_of(two_days)
    assert [first.label, second.label] == ["Day 1", "Day 2"] and first.presences.get().registration == asha
    assert "One for each day" not in client.get(address).content.decode()

    page = page_of(client, two_days)  # today is the second day
    assert "0 of 2 are here" in words(page) and first.get_absolute_url() in page
    assert f'href="{second.get_absolute_url()}" aria-current="page"' in page
    for place in (asha, ravi):
        tick(client, place, on=second)
    assert "1 of 2 are here" in words(client.get(first.get_absolute_url()).content.decode())  # each has its own ticks
    numbers = report_numbers(two_days)
    assert (numbers["attended"], numbers["each_time"]) == (2, [("Day 1", 1), ("Day 2", 2)])
    assert [str(presence.list) for presence in noted_about(asha)] == ["Day 1", "Day 2"]
    page = client.get(reverse("event_report", args=[two_days.slug])).content.decode()
    assert "Day 1: 1 Day 2: 2" in words(page)


def test_ticks_from_today_make_the_first_list_that_of_today(two_days, organiser, come):
    note(list_to_tick(two_days), come(two_days, "Asha Rao"), True, by=organiser)
    one_for_each_day(two_days, by=organiser)
    first, second = lists_of(two_days)
    assert not first.presences.exists() and second.presences.count() == 1


def test_a_list_for_each_round_has_only_the_teams_that_go_on(client, ideathon, organiser, come):
    rocket, comet = (Team.objects.create(event=ideathon, name=name) for name in ("Rocket", "Comet"))
    meera, alone = come(ideathon, "Meera", comet), come(ideathon, "Alone")
    come(ideathon, "Asha", rocket)
    now = timezone.now()
    first, second = (Round.objects.create(event=ideathon, name=f"Round {n}", position=n, opens_at=now + timedelta(hours=3 * n)) for n in (1, 2))
    client.force_login(organiser)
    client.post(reverse("name_lists_for_all", args=[ideathon.slug]), {"of": "rounds"})
    one, two = lists_of(ideathon)
    assert (one.round, two.round) == (first, second)
    assert names_on(one) == ["Meera", "Asha", "Alone"]
    RoundOutcome.objects.create(round=first, team=rocket, advanced=True, decided_by=organiser)
    RoundOutcome.objects.create(round=first, team=comet, advanced=False, decided_by=organiser)
    assert names_on(two) == ["Asha"]
    page = client.get(two.get_absolute_url()).content.decode()
    assert "Asha" in page and "Meera" not in page
    # Someone who was noted before the teams were chosen stays on the list.
    note(two, meera, True, by=organiser)
    assert names_on(two) == ["Meera", "Asha"] and alone not in people_on(two)
    first.name = "The first look"
    first.save()
    assert lists_of(ideathon)[0].label == "The first look"  # a round's list is called like the round


def test_one_more_list(client, session, organiser, come):
    asha = come(session, "Asha Rao")
    note(list_to_tick(session), asha, True, by=organiser)
    client.force_login(organiser)
    address = reverse("name_lists", args=[session.slug])
    page = client.post(address, {"name": "", "starts_at": ""}).content.decode()
    assert "Give the list a name" in page and len(lists_of(session)) == 1
    starts = timezone.localtime(session.starts_at) + timedelta(hours=2)
    client.post(address, {"name": "After  lunch", "starts_at": starts.strftime("%Y-%m-%dT%H:%M")})
    first, second = lists_of(session)
    assert [first.label, second.label] == ["On arrival", "After lunch"] and first.presences.exists() and not second.presences.exists()
    page = client.post(address, {"name": "after lunch", "starts_at": ""}).content.decode()
    assert "There is a list called after lunch already." in page and len(lists_of(session)) == 2

    answer = client.post(reverse("name_list_rename", args=[session.slug, second.pk]), {"name": "After the break"})
    assert said(answer) == "Saved." and lists_of(session)[1].name == "After the break"
    assert said(client.post(reverse("name_list_remove", args=[session.slug, first.pk]))) == "Somebody is ticked on On arrival, so it stays."
    assert said(client.post(reverse("name_list_remove", args=[session.slug, second.pk]))) == "The list After the break is gone."
    assert lists_of(session) == [first]


def test_a_list_on_which_every_tick_was_taken_away_can_go(session, organiser, come):
    asha = come(session, "Asha Rao")
    on = add_list(session, "After lunch", by=organiser)
    note(on, asha, True, by=organiser)
    with pytest.raises(AttendanceError):
        remove_list(on)
    untick(on, asha, by=organiser)
    remove_list(on)
    assert [one.label for one in lists_of(session)] == ["On arrival"] and not Presence.objects.exists()
    with pytest.raises(AttendanceError):
        rename_list(lists_of(session)[0], " ")


def test_which_list_is_open_at_first(make_event, organiser):
    """The one for now: today's last that has begun, or today's first; on a day without one, the last before it."""
    now = timezone.localtime().replace(hour=12, minute=0)
    event = make_event(kind="session", starts_at=now, ends_at=now + timedelta(hours=8))

    def at(*hours):
        return [AttendanceList(event=event, name=f"At {hour}", opens_at=timezone.now() + timedelta(hours=hour)) for hour in hours]

    assert list_now([]) is None and list_now([AttendanceList(event=event)]).name == ""
    before, just_now, soon = at(-26, -.1, .3)
    assert list_now([before, just_now]) == just_now and list_now([before, just_now, soon]) == soon
    assert list_now([before]) == before
    tomorrow = AttendanceList(event=event, name="Tomorrow", opens_at=timezone.now() + timedelta(days=1))
    assert list_now([before, tomorrow]) == before and list_now([tomorrow]) == tomorrow


def test_only_whoever_takes_attendance_everywhere_changes_the_lists(client, session, volunteer, organiser):
    on = list_to_tick(session)
    posts = [(reverse("name_lists", args=[session.slug]), {"name": "Mine"}), (reverse("name_lists_for_all", args=[session.slug]), {"of": "days"}),
             (reverse("name_list_rename", args=[session.slug, on.pk]), {"name": "Mine"}), (reverse("name_list_remove", args=[session.slug, on.pk]), {})]
    assert {client.post(address, data).status_code for address, data in posts} == {403}
    change_job(session.jobs.organisers().get(), switches={"take_attendance": False})
    client.force_login(organiser)
    assert {client.post(address, data).status_code for address, data in posts} == {403}
    assert lists_of(session) == [on] and on.label == "The whole event"


# --- Counting ---------------------------------------------------------------------------------------


def test_everyone_who_came_counts_once(session, organiser, come):
    asha, ravi, gone = come(session, "Asha"), come(session, "Ravi"), come(session, "Gone")
    second = add_list(session, "After lunch", by=organiser)
    first = lists_of(session)[0]
    for on, place in ((first, asha), (second, asha), (second, ravi), (first, gone)):
        note(on, place, True, by=organiser)
    Registration.objects.filter(pk=gone.pk).update(status="cancelled")  # as an older version of the portal could do it
    counted = with_counts(Event.objects).get(pk=session.pk)
    assert (counted.registered, counted.came) == (2, 2)
    assert report_numbers(session)["attended"] == 2 and session.registrations.who_came().count() == 3


def test_whoever_came_keeps_their_place(session, organiser, come):
    asha, on = come(session, "Asha Rao"), list_to_tick(session)
    note(on, asha, True, by=organiser)
    with pytest.raises(RegistrationError, match="was marked as here, so they keep their place. If that was a mistake, change their attendance first."):
        cancel(asha, by=organiser)
    with pytest.raises(RegistrationError, match="You were already marked as here"):
        cancel(asha, by=asha.person)
    untick(on, asha, by=organiser)
    cancel(asha, by=organiser)
    assert not Registration.objects.get(pk=asha.pk).is_confirmed


# --- On paper, and afterwards -----------------------------------------------------------------------


def test_the_list_on_paper_is_the_same_list(client, ideathon, volunteer, come, organiser):
    team = Team.objects.create(event=ideathon, name="Rocket")
    asha = come(ideathon, "Asha Rao", team)
    come(ideathon, "Alone")
    tick(client, asha)
    client.force_login(organiser)
    for address in (reverse("who_came_print", args=[ideathon.slug]), reverse("who_came_print", args=[ideathon.slug, list_to_tick(ideathon).pk])):
        page = client.get(address).content.decode()
        assert page.index("Asha Rao") < page.index("Alone") and "Rocket" in page and "✓" in page
        assert "Pass code" not in page and asha.pass_code_display not in page


def test_the_report_says_how_people_were_noted(client, session, volunteer, come, organiser):
    tick(client, come(session, "Asha Rao"))
    client.post(reverse("who_came_add", args=[session.slug, list_to_tick(session).pk]), {"name": "Ravi Kumar", "kl_id_or_email": "2300099999"})
    client.force_login(organiser)
    page = client.get(reverse("event_report", args=[session.slug])).content.decode()
    assert "Ticked on the list: 1 Walk-in: 1" in words(page) and "Scan" not in page and "Each time" not in page and "results published" not in page


def test_an_excel_file_has_only_the_columns_an_event_needs(client, session, ideathon, volunteer, come, organiser):
    tick(client, come(session, "Asha Rao"))
    [asha] = rows_of(session, "attendance", organiser)
    assert (asha["Name"], asha["Came"], asha["How"], asha["Ticked by"]) == ("Asha Rao", "Yes", "Ticked on the list", "Vikram Volunteer")
    assert not {"Gate", "Team", "Pass code"} & set(asha)
    team = Team.objects.create(event=ideathon, name="Rocket", project_title="Clean water")
    tick(client, come(ideathon, "Ravi", team))
    [ravi] = rows_of(ideathon, "attendance", organiser)
    assert ravi["Team"] == "Rocket" and "Gate" not in ravi
    [team] = rows_of(ideathon, "teams", organiser)
    assert "Project title" in team and not {"Room", "Mentor", "Category"} & set(team)


def test_the_excel_file_of_an_event_with_more_lists(two_days, organiser, come):
    asha, ravi, meera = (come(two_days, name, student_id=f"23000{n}1111") for n, name in enumerate(("Asha", "Ravi", "Meera")))
    one_for_each_day(two_days, by=organiser)
    first, second = lists_of(two_days)
    for on, place in ((first, asha), (second, asha), (second, ravi)):
        note(on, place, True, by=organiser)
    untick(second, ravi, by=organiser, why="Wrong Ravi")
    rows = {row["Name"]: row for row in rows_of(two_days, "attendance", organiser)}
    assert [(name, row["Came"], row["Day 1"], row["Day 2"]) for name, row in sorted(rows.items())] == [
        ("Asha", "Yes", "Yes", "Yes"), ("Meera", "No", "No", "No"), ("Ravi", "No", "No", "No")]
    assert rows["Asha"]["KL ID"] == "2300001111" and "Ticked by" not in rows["Asha"]
    ticks = [(row["Name"], row["List"], row["Tick"], row["Why"]) for row in rows_of(two_days, "attendance", organiser, sheet=1)]
    assert ticks == [("Asha", "Day 1", "Here", None), ("Asha", "Day 2", "Here", None), ("Ravi", "Day 2", "Here", None),
                     ("Ravi", "Day 2", "Taken away", "Wrong Ravi")]


def test_the_page_of_one_person_says_where_they_were(client, session, organiser, come):
    asha, on = come(session, "Asha Rao"), list_to_tick(session)
    client.force_login(organiser)
    address = reverse("participant", args=[session.slug, asha.pk])
    assert "Here since" not in client.get(address).content.decode()
    note(on, asha, True, by=organiser)
    assert "Here since" in client.get(address).content.decode()
    second = add_list(session, "After lunch", by=organiser)
    note(second, asha, True, by=organiser)
    untick(second, asha, by=organiser)
    page = client.get(address).content.decode()
    assert "On arrival: here since" in page and "After lunch" not in page


def test_a_round_that_is_deleted_leaves_its_list(ideathon, organiser, come):
    asha = come(ideathon, "Asha", Team.objects.create(event=ideathon, name="Rocket"))
    rounds = [Round.objects.create(event=ideathon, name=f"Round {n}", position=n) for n in (1, 2)]
    one_for_each_round(ideathon, by=organiser)
    on = lists_of(ideathon)[1]
    note(on, asha, True, by=organiser)
    rounds[1].delete()
    assert AttendanceList.objects.get(pk=on.pk).label == "Round 2" and came(asha)
