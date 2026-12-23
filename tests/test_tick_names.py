"""The list of names of an event without passes: whoever comes gets a tick, from a volunteer or an organiser."""

import re
from io import BytesIO

import pytest
from django.urls import reverse
from openpyxl import load_workbook

from access.services import change_job, give_job
from checkin import selectors
from checkin.models import CheckIn
from events.exports import build_export
from events.selectors import report_numbers
from hackathon.models import Team, TeamMember
from people.models import Person
from registrations.models import Registration
from registrations.services import cancel, register

pytestmark = pytest.mark.django_db
Method = CheckIn.Method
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
def volunteer(client, session, ideathon, make_person):
    """Helps at both events, and is signed in."""
    person = make_person(full_name="Vikram Volunteer")
    for event in (session, ideathon):
        give_job(event, person, "volunteer")
    client.force_login(person)
    return person


def page_of(client, event) -> str:
    return client.get(reverse("door", args=[event.slug])).content.decode()


def tick(client, place, here="1", **extra):
    return client.post(reverse("door_tick", args=[place.event.slug, place.pk]), {"here": here}, **extra)


def words(html) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


# --- The page ---------------------------------------------------------------------------------------


def test_everyone_with_a_place_is_on_the_list_by_name(client, session, volunteer, come):
    zoya = come(session, "Zoya Khan", student_id="2300011111", phone="9811111111", email="zoya@gmail.com")
    come(session, "asha rao", institution="Loyola College")
    gone = come(session, "Gone Again")
    cancel(gone, by=gone.person)
    tick(client, zoya)
    page = page_of(client, session)
    assert [group.team for group in selectors.names(session)] == [None]
    assert [place.person.full_name for place in selectors.names(session)[0].people] == ["asha rao", "Zoya Khan"]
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
    groups = selectors.names(ideathon)
    assert [(group.team, [place.person.full_name for place in group.people]) for group in groups] == [
        (first, ["Asha", "Ravi"]), (second, ["Meera"]), (None, ["Alone"])]
    page = page_of(client, ideathon)
    assert page.index("Rocket") < page.index("Comet") < page.index("Not in a team")
    assert page.count("All here") == 2  # one for each team, none for whoever is in no team


def test_nobody_on_the_list_yet(client, session, volunteer):
    page = page_of(client, session)
    assert "Nobody is on the list yet" in page and reverse("door_walk_in", args=[session.slug]) in page


def test_an_event_with_passes_keeps_the_scanner(client, event, come, organiser):
    come(event, "Asha Rao")
    client.force_login(organiser)
    assert "Asha Rao" not in page_of(client, event) and "door.js" in page_of(client, event)
    event.blocks = [block for block in event.blocks if block != "pass"]
    event.save()
    assert "Asha Rao" in page_of(client, event) and "door.js" not in page_of(client, event)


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


# --- A tick -----------------------------------------------------------------------------------------


def test_a_tick_says_who_when_and_how(client, session, volunteer, come):
    asha = come(session, "Asha Rao")
    answer = tick(client, asha)
    assert answer.status_code == 302 and answer["Location"] == f"{reverse('door', args=[session.slug])}#name-{asha.pk}"
    checkin = CheckIn.objects.get()
    assert (checkin.registration, checkin.method, checkin.checked_in_by, checkin.is_active) == (asha, Method.LIST, volunteer, True)


def test_two_volunteers_who_tick_the_same_name_dont_undo_each_other(client, session, volunteer, come):
    asha = come(session, "Asha Rao")
    for _ in range(2):  # the second one's page still shows her without a tick
        tick(client, asha)
    assert asha.checkins.count() == 1 and asha.active_checkin()
    for _ in range(2):
        tick(client, asha, here="0")
    assert asha.active_checkin() is None and asha.checkins.get().undone_by == volunteer
    tick(client, asha)
    assert asha.active_checkin() and asha.checkins.count() == 2  # the first one stays in the records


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
    gone = come(ideathon, "Gone", team)
    cancel(gone, by=gone.person)
    tick(client, asha)
    address = reverse("door_tick_team", args=[ideathon.slug, team.pk])
    said = client.post(address, **HTMX).content.decode()
    assert "2 of 2" in words(said) and "2 of 3 are here" in words(said)
    assert asha.checkins.count() == 1 and ravi.active_checkin() and not meera.active_checkin() and not gone.active_checkin()
    assert client.post(address)["Location"] == f"{reverse('door', args=[ideathon.slug])}#team-{team.pk}"


def test_someone_whose_place_is_gone_gets_no_tick(client, session, volunteer, come):
    """They cancelled while the page was open: the list is shown again, without them."""
    asha = come(session, "Asha Rao")
    cancel(asha, by=asha.person)
    answer = tick(client, asha, **HTMX)
    assert answer.status_code == 204 and answer["HX-Refresh"] == "true" and not CheckIn.objects.exists()


def test_only_who_takes_attendance_at_this_event_ticks(client, session, ideathon, volunteer, come, make_person, make_event):
    asha, row = come(session, "Asha Rao"), session.jobs.volunteers().get()
    assert client.post(reverse("door_tick", args=[ideathon.slug, asha.pk]), {"here": "1"}).status_code == 404  # she is at another event
    change_job(row, is_active=False)
    assert tick(client, asha).status_code == 403 and client.get(reverse("door", args=[session.slug])).status_code == 403
    for person in (asha.person, make_person()):
        client.force_login(person)
        assert tick(client, asha).status_code == 403
    assert client.get(reverse("door_tick", args=[session.slug, asha.pk])).status_code == 405
    assert not CheckIn.objects.exists()


def test_who_was_signed_out_goes_to_the_sign_in_page_as_a_whole(client, session, volunteer, come):
    """And doesn't get that page in place of a name."""
    asha = come(session, "Asha Rao")
    client.logout()
    answer = tick(client, asha, **HTMX)
    assert answer.status_code == 204 and answer["HX-Refresh"] == "true" and not answer.content
    assert reverse("signin") in client.get(reverse("door", args=[session.slug]))["Location"]


# --- Someone who isn't on the list ------------------------------------------------------------------


def test_someone_new_goes_on_the_list_with_a_tick(client, session, volunteer, come):
    here, address = come(session, "Asha Rao", student_id="2300012345"), reverse("door_walk_in", args=[session.slug])
    page = client.get(address).content.decode()
    assert "Add someone who came" in page and "scan" not in page and 'name="kind"' not in page  # there is no pass that could fail
    page = client.post(address, {"name": "Ravi Kumar", "kl_id_or_email": "2300099999", "phone": ""}).content.decode()
    assert "<strong>Ravi Kumar</strong> is here and on the list." in page
    ravi = Registration.objects.get(event=session, person__student_id="2300099999")
    assert ravi.source == Registration.Source.WALK_IN and ravi.active_checkin().method == Method.WALK_IN

    # Someone who was on the list and only not found: an ordinary tick.
    client.post(address, {"name": "Asha", "kl_id_or_email": "2300012345", "phone": ""})
    assert here.active_checkin().method == Method.LIST and Person.objects.filter(student_id="2300012345").count() == 1
    numbers = report_numbers(session)
    assert (numbers["ticked"], numbers["walk_ins"], numbers["attended"]) == (1, 1, 2)
    assert "was here already" in client.post(address, {"name": "Asha", "kl_id_or_email": "2300012345", "phone": ""}).content.decode()


# --- On paper, and afterwards -----------------------------------------------------------------------


def test_the_list_on_paper_is_the_same_list(client, ideathon, volunteer, come, organiser):
    team = Team.objects.create(event=ideathon, name="Rocket")
    asha = come(ideathon, "Asha Rao", team)
    come(ideathon, "Alone")
    tick(client, asha)
    address = reverse("door_list", args=[ideathon.slug])
    assert client.get(address).status_code == 403  # it is for organisers
    client.force_login(organiser)
    page = client.get(address).content.decode()
    assert page.index("Asha Rao") < page.index("Alone") and "Rocket" in page and "✓" in page
    assert "Pass code" not in page and asha.pass_code_display not in page
    assert client.get(reverse("door_counts", args=[ideathon.slug]))["Location"] == reverse("door", args=[ideathon.slug])


def test_the_report_says_how_people_were_ticked(client, session, volunteer, come, organiser):
    tick(client, come(session, "Asha Rao"))
    client.post(reverse("door_walk_in", args=[session.slug]), {"name": "Ravi Kumar", "kl_id_or_email": "2300099999", "phone": ""})
    client.force_login(organiser)
    page = client.get(reverse("event_report", args=[session.slug])).content.decode()
    assert "Ticked on the list 1, added on the day 1" in page and "Scans" not in page and "results published" not in page


def test_an_excel_file_has_only_the_columns_an_event_needs(client, session, ideathon, volunteer, come, organiser):
    def headers(event, kind="attendance"):
        sheet = load_workbook(BytesIO(build_export(event, kind, organiser)[1])).worksheets[0]
        return [cell.value for cell in sheet[1]]

    tick(client, come(session, "Asha Rao"))
    assert "Gate" not in headers(session) and "Team" not in headers(session) and "Checked in by" in headers(session)
    team = Team.objects.create(event=ideathon, name="Rocket", project_title="Clean water")
    tick(client, come(ideathon, "Ravi", team))
    assert "Team" in headers(ideathon) and "Gate" not in headers(ideathon)
    teams = headers(ideathon, "teams")
    assert "Project title" in teams and not {"Room", "Mentor", "Category"} & set(teams)
