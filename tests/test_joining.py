"""Getting a place at an event and giving it back, whichever way somebody comes in: the website, a leader, an Excel sheet, an
organiser's page or the desk at the door."""

from datetime import timedelta
from importlib import import_module

import pytest
from django.apps import apps
from django.urls import reverse
from django.utils import timezone

from checkin.services import WalkInError, check_in, walk_in
from events.models import Question
from hackathon import services as sheets
from hackathon.models import Team
from mailer.models import OutboxEmail
from people.models import Person
from registrations.models import Registration
from registrations.selectors import signup_state
from registrations.services import RegistrationError, add_person, cancel, cancel_all, register
from results.models import Result
from teams.services import TeamError, join, membership_of, new_team
from teams.signup import register_team
from tests.reading import main_words
from tests.signing_up import new_team as boxes
from tests.test_team_import import xlsx

Source = Registration.Source


@pytest.fixture
def ideathon(make_event):
    return make_event(kind="ideathon", title="Idea Sprint", kl_only=False, team_size_min=1, team_size_max=4)


@pytest.fixture
def pitching(make_event):
    return make_event(kind="pitching", title="Pitch Night", kl_only=True, team_size_min=1, team_size_max=4)


@pytest.fixture
def kl_person(make_person):
    def make(number, **details):
        email = f"{number}@kluniversity.in"
        return make_person(email=email, kl_email=email, student_id=str(number), kl_verified_at=timezone.now(), **details)

    return make


@pytest.fixture
def team_at(make_person):
    """A team of these people, the first one its leader: ({name: their place}, the team)."""

    def make(event, name, *people):
        team, places = new_team(event, name), {}
        for person in people:
            places[person] = add_person(event, make_person(full_name=person, email=f"{person.lower().replace(' ', '.')}@example.com"),
                                        source=Source.IMPORT, by=None).registration
            join(places[person], team)
        return places, team

    return make


def leader(team):
    [member] = team.members.filter(is_leader=True)
    return member.registration.person.full_name


def names(team):
    return sorted(team.members.values_list("registration__person__full_name", flat=True))


def messages_after(response):
    return [str(message) for message in response.context["messages"]]


# --- One way in ------------------------------------------------------------------------------------


def test_add_person_finds_the_one_who_is_here_already(ideathon, make_person, organiser, django_capture_on_commit_callbacks):
    asha = make_person(full_name="Asha Rao", email="asha@example.com")
    with django_capture_on_commit_callbacks(execute=True):
        added = add_person(ideathon, {"name": "As Typed", "email": "ASHA@example.com"}, source=Source.IMPORT, by=organiser, tell=True)
        again = add_person(ideathon, asha, source=Source.IMPORT, by=organiser, tell=True)
        new = add_person(ideathon, {"name": "Neha Joshi", "email": "neha@example.com"}, source=Source.IMPORT, by=organiser)
    assert (added.registration.person, added.new_here, added.new_person) == (asha, True, False)
    assert (again.registration, again.new_here) == (added.registration, False)
    assert (new.registration.person.full_name, new.new_person) == ("Neha Joshi", True)
    assert added.registration.created_by == organiser
    assert [mail.to_email for mail in OutboxEmail.objects.all()] == ["asha@example.com"]  # once, and only where that was asked for


def test_answers_are_added_to_the_ones_somebody_gave(ideathon, make_person, organiser):
    asha = make_person()
    register(event=ideathon, person=asha, answers={"food": "Veg", "size": "M"})
    place = add_person(ideathon, asha, source=Source.IMPORT, by=organiser, answers={"size": "L"}).registration
    place.refresh_from_db()
    assert place.answers == {"food": "Veg", "size": "L"}


def test_an_event_for_kl_people_only(client, pitching, kl_person, make_person, organiser):
    """Nobody else signs up there or is brought in by a leader. Only an organiser may add someone from elsewhere."""
    asha, outsider = kl_person(2300011111, full_name="Asha Rao"), make_person(email="out@example.com", full_name="Out Sider")
    with pytest.raises(RegistrationError, match="people from KL University only"):
        register(event=pitching, person=outsider)
    client.force_login(asha)
    url = reverse("register", args=[pitching.slug])
    page = client.post(url, boxes("Rockets", ("new@example.com", "Someone New"), "out@example.com")).content.decode()
    assert page.count("This event is for people from KL University only, so give their KL ID or their KL email.") == 2
    assert not pitching.registrations.exists() and not Person.objects.filter(email="new@example.com").exists()
    assert client.post(url, boxes("Rockets", ("2300011112", "Ravi Kumar"))).status_code == 302
    assert names(Team.objects.get(name="Rockets")) == ["Asha Rao", "Ravi Kumar"]
    assert add_person(pitching, outsider, source=Source.IMPORT, by=organiser).new_here


def test_a_place_for_a_whole_team_or_for_nobody(client, ideathon, make_person):
    asha = make_person(full_name="Asha Rao")
    client.force_login(asha)
    url = reverse("register", args=[ideathon.slug])
    page = client.post(url, boxes("Rockets", ("neha@example.com", "Neha Joshi"), "imran@example.com")).content.decode()
    assert "imran@example.com is new here, so give their name too." in page and 'value="neha@example.com"' in page
    assert not Registration.objects.exists() and not Team.objects.exists() and Person.objects.count() == 1
    client.post(url, boxes("Rockets", ("neha@example.com", "Neha Joshi"), ("imran@example.com", "Imran Khan")))
    team = Team.objects.get()
    assert names(team) == ["Asha Rao", "Imran Khan", "Neha Joshi"] and leader(team) == "Asha Rao"


@pytest.mark.parametrize(("typed", "wrong"), [
    ("23000", "23000 isn&#x27;t a KL ID."),
    ("neha@", "neha@ isn&#x27;t a whole email address."),
    ("asha@example.com", "asha@example.com is you. Name only your teammates."),
])
def test_what_a_leader_types_is_checked(client, ideathon, make_person, typed, wrong):
    client.force_login(make_person(email="asha@example.com"))
    page = client.post(reverse("register", args=[ideathon.slug]), boxes("Rockets", (typed, "Neha"))).content.decode()
    assert wrong in page and not Registration.objects.exists()


def test_someone_can_be_named_once(ideathon, make_person):
    asha, ravi = make_person(), make_person(email="ravi@example.com", student_id="2300011112")
    with pytest.raises(TeamError, match="ravi@example.com is someone you have named already"):
        register_team(ideathon, asha, "Rockets", [{"student_id": ravi.student_id}, {"email": ravi.email}])


def test_signing_up_without_a_team(client, ideathon, make_person):
    client.force_login(make_person())
    url = reverse("register", args=[ideathon.slug])
    page = client.get(url).content.decode()
    assert "I lead a team" in page and "Not yet, or I don't lead it" in page
    assert "This field is required." in client.post(url, {"team-name": "Rockets"}).content.decode()  # one of the two
    done = client.post(url, {"team-lead": "no", "team-name": "Left over"}, follow=True)
    assert messages_after(done) == ["You have a place. You can start a team here, or a leader can add you to theirs."]
    assert Registration.objects.get().is_confirmed and not Team.objects.exists()


def test_where_everybody_comes_alone_each_one_names_their_team(client, make_event, make_person):
    """The judges mark teams, so somebody who pitches alone is a team of one."""
    event = make_event(kind="ideathon", kl_only=False, team_size_min=1, team_size_max=1)
    client.force_login(make_person(full_name="Asha Rao"))
    url = reverse("register", args=[event.slug])
    page = client.get(url).content.decode()
    assert "Name of your team" in page and "I lead a team" not in page and "KL ID or email" not in page
    client.post(url, boxes("Solo Act"))
    assert names(Team.objects.get(name="Solo Act")) == ["Asha Rao"]


@pytest.mark.parametrize(("kind", "what_next"), [
    ("ideathon", "You can cancel until they put you in a team."),
    ("hackathon", "Your team shows on My events once they put you in one."),
])
def test_once_teams_are_locked_people_sign_up_on_their_own(client, make_event, make_person, kind, what_next):
    event = make_event(kind=kind, kl_only=False, students_form_teams=False)
    client.force_login(make_person())
    url = reverse("register", args=[event.slug])
    page = main_words(client.get(url))
    assert "The organisers have locked teams. You sign up on your own, and they put you in a team." in page and what_next in page
    client.post(url, boxes("Rockets"))
    assert Registration.objects.get().is_confirmed and not Team.objects.exists()


def test_nobody_signs_up_once_the_winners_are_shown(client, make_event, make_person, organiser):
    event = make_event(starts_at=timezone.now() - timedelta(hours=1))
    assert signup_state(event) == (True, "")
    winner, _ = register(event=event, person=make_person())
    Result.objects.create(event=event, registration=winner, position="First prize", status=Result.Status.PUBLISHED, drafted_by=organiser, checked_by=make_person())
    client.force_login(make_person())
    page = client.post(reverse("register", args=[event.slug]), {}).content.decode()
    assert "The winners are here already, so sign-up is over." in page and event.registrations.count() == 1


def test_the_desk_at_the_door_uses_the_same_way_in(make_event, make_person, organiser):
    event = make_event()
    asha = make_person(full_name="Asha Rao", email="asha@example.com")
    come = lambda name, **details: walk_in(event, **{"name": name, "email": "", "kl_id": "", "phone": "", "kind": "walk_in", "by": organiser, **details})  # noqa: E731
    assert come("As Typed", email="asha@example.com").registration.person == asha
    new = come("Ravi Kumar", kl_id="2300011112").registration
    assert (new.person.email, new.person.institution, new.source) == ("2300011112@kluniversity.in", "KL University", Source.WALK_IN)
    for _ in range(2):
        make_person(contact_email="shared@example.com")
    with pytest.raises(WalkInError, match="More than one person has this email, so an ID is needed too."):
        come("Who", email="shared@example.com")


# --- The answers of a sheet ------------------------------------------------------------------------


def test_answers_in_a_sheet_are_read_like_those_on_the_website(ideathon, organiser):
    """An answer that can't be one is left out and said, and the person still gets their place."""
    for n, (key, label, kind, options) in enumerate([
        ("food", "Food", "choice", ["Veg", "Non-veg"]), ("classes", "Classes", "multi_choice", ["Drawing", "Talking, fast", "Code"]),
        ("first", "First time", "yes_no", []), ("age", "Age", "number", []), ("bother", "What bothers you", "long_text", []),
    ]):
        Question.objects.create(event=ideathon, key=key, label=label, kind=kind, options=options, position=n)
    report = sheets.import_students(ideathon, xlsx([
        ["Name", "Email", "Food", "Classes", "First time", "Age", "What bothers you"],
        ["Asha Rao", "asha@example.com", "VEG", "code, drawing", "Y", 20.0, "Shade on the way to C Block"],
        ["Ravi Kumar", "ravi@example.com", "Fish", "Talking, fast", "perhaps", "twenty", ""],
    ]), by=organiser)
    answers = {place.person.full_name: place.answers for place in ideathon.registrations.all()}
    assert answers == {
        "Asha Rao": {"food": "Veg", "classes": ["Code", "Drawing"], "first": "yes", "age": "20", "bother": "Shade on the way to C Block"},
        "Ravi Kumar": {"classes": ["Talking, fast"]},
    }
    assert report.problems == [] and report.warnings == [
        'Row 3: "Fish" was left out as the answer to "Food": the answers are Veg, Non-veg.',
        'Row 3: "perhaps" was left out as the answer to "First time": it is a question for yes or no.',
        'Row 3: "twenty" was left out as the answer to "Age": it asks for a number.',
    ]


# --- Moving someone to another team ----------------------------------------------------------------


def on_the_people_page(client, event, place, team):
    client.post(reverse("participants_ticked", args=[event.slug]), {"ids": [place.pk], "do": "team", "sure": 1, "team": team.pk})


def by_their_page(client, event, place, team):
    url = reverse("hackathon_manage_student_edit", args=[event.slug, place.pk])
    fields = client.get(url).context["forms"][0].fields.items()
    client.post(url, {**{f"d-{name}": field.initial or "" for name, field in fields}, "t-team": team.pk})


def by_ticking(client, event, place, team):
    client.post(reverse("hackathon_manage_students_bulk", args=[event.slug]), {"ids": [place.pk], "do": "team", "team": team.pk})


def by_a_sheet(client, event, place, team):
    report = sheets.import_students(event, xlsx([["Name", "Email", "Team"], [place.person.full_name, place.person.email, team.name]]))
    assert report.problems == []


@pytest.mark.parametrize(("kind", "move"), [("ideathon", on_the_people_page), ("ideathon", by_a_sheet), ("hackathon", by_their_page), ("hackathon", by_ticking)])
def test_when_a_leader_moves_the_lead_stays_behind(client, make_event, admin_user, team_at, kind, move):
    event = make_event(kind=kind, team_size_min=1, team_size_max=4)
    old, rockets = team_at(event, "Rockets", "Asha Rao", "Ravi Kumar", "Meera Iyer")
    _, comets = team_at(event, "Comets", "Kiran Das")
    client.force_login(admin_user)
    move(client, event, old["Asha Rao"], comets)
    assert names(comets) == ["Asha Rao", "Kiran Das"] and leader(comets) == "Kiran Das"
    assert names(rockets) == ["Meera Iyer", "Ravi Kumar"] and leader(rockets) == "Ravi Kumar"  # there the longest


# --- One way out -----------------------------------------------------------------------------------


def from_the_people_page(client, event, place):
    return client.post(reverse("participants_ticked", args=[event.slug]), {"ids": [place.pk], "do": "remove", "sure": 1}, follow=True)


def by_the_remove_button(client, event, place):
    return client.post(reverse("hackathon_manage_student_remove", args=[event.slug, place.pk]), follow=True)


def by_ticking_them(client, event, place):
    return client.post(reverse("hackathon_manage_students_bulk", args=[event.slug]), {"ids": [place.pk], "do": "remove"}, follow=True)


@pytest.mark.parametrize(("kind", "remove"), [("ideathon", from_the_people_page), ("hackathon", by_the_remove_button), ("hackathon", by_ticking_them)])
def test_whoever_was_here_keeps_their_place_and_their_team(client, make_event, admin_user, team_at, kind, remove):
    event = make_event(kind=kind, team_size_min=1, team_size_max=4)
    places, team = team_at(event, "Rockets", "Asha Rao", "Ravi Kumar")
    check_in(places["Ravi Kumar"], by=admin_user, method="manual")
    client.force_login(admin_user)
    said = " ".join(messages_after(remove(client, event, places["Ravi Kumar"])))
    assert "Ravi Kumar was already marked as here, so they keep their place." in said
    remove(client, event, places["Asha Rao"])
    assert names(team) == ["Ravi Kumar"] and leader(team) == "Ravi Kumar"
    assert list(event.registrations.filter(status="confirmed")) == [places["Ravi Kumar"]]


def test_giving_your_place_back(client, ideathon, team_at):
    places, team = team_at(ideathon, "Rockets", "Asha Rao", "Ravi Kumar")
    for name, left in (("Asha Rao", ["Ravi Kumar"]), ("Ravi Kumar", None)):
        place = places[name]
        client.force_login(place.person)
        done = client.post(reverse("cancel_registration", args=[place.pass_code]), follow=True)
        assert messages_after(done) == ["You gave your place at Idea Sprint back."]
        place.refresh_from_db()
        assert not place.is_confirmed and membership_of(place) is None
        assert left is None or names(team) == left and leader(team) == "Ravi Kumar"
    assert not Team.objects.filter(pk=team.pk).exists()  # nobody is in it any more


def test_when_somebody_can_give_their_place_back(client, ideathon, admin_user, team_at):
    places, team = team_at(ideathon, "Rockets", "Asha Rao", "Ravi Kumar")
    asha = places["Asha Rao"]
    client.force_login(asha.person)
    give_back = lambda: messages_after(client.post(reverse("cancel_registration", args=[asha.pass_code]), follow=True))  # noqa: E731
    ideathon.students_form_teams = False
    ideathon.save()
    assert give_back() == ["The organisers have locked teams. Tell the organisers if you can't come."]
    ideathon.students_form_teams = True
    ideathon.save()
    check_in(asha, by=admin_user, method="manual")
    assert give_back() == ["You were already marked as here, so you keep your place."]
    ideathon.starts_at = timezone.now() - timedelta(minutes=1)
    ideathon.save()
    assert give_back() == ["The event has started, so you can't cancel your place any more."]
    asha.refresh_from_db()
    assert asha.is_confirmed and names(team) == ["Asha Rao", "Ravi Kumar"]


def test_cancelling_many_says_who_stayed(ideathon, admin_user, team_at):
    places, team = team_at(ideathon, "Rockets", "Asha Rao", "Ravi Kumar", "Meera Iyer")
    check_in(places["Ravi Kumar"], by=admin_user, method="manual")
    assert cancel_all(places.values(), by=admin_user) == (2, ["Ravi Kumar was already marked as here, so they keep their place."])
    assert names(team) == ["Ravi Kumar"]


def test_the_teams_of_the_version_before_lose_whoever_gave_their_place_back(ideathon, team_at):
    """It left them in their team, also as its leader."""
    places, rockets = team_at(ideathon, "Rockets", "Asha Rao", "Ravi Kumar", "Neha Joshi")
    alone, solo = team_at(ideathon, "Solo Act", "Kiran Das")
    gone = [places["Asha Rao"].pk, alone["Kiran Das"].pk]
    Registration.objects.filter(pk__in=gone).update(status=Registration.Status.CANCELLED)
    import_module("hackathon.migrations.0024_no_place_no_team").take_out(apps, None)
    assert names(rockets) == ["Neha Joshi", "Ravi Kumar"] and leader(rockets) == "Ravi Kumar"
    assert names(solo) == [] and Team.objects.filter(pk=solo.pk).exists()


def test_a_cancelled_place_that_was_still_in_a_team_is_put_right(ideathon, admin_user, team_at):
    """Older versions left those behind."""
    places, team = team_at(ideathon, "Rockets", "Asha Rao", "Ravi Kumar")
    Registration.objects.filter(pk=places["Asha Rao"].pk).update(status="cancelled")
    assert cancel(places["Asha Rao"], by=admin_user) == team and names(team) == ["Ravi Kumar"]


def test_a_refused_row_of_teams_leaves_no_team_behind(ideathon, team_at, organiser):
    team_at(ideathon, "Rockets", "Asha Rao")
    report = sheets.import_teams(ideathon, xlsx([
        ["Team", "Member 1 name", "Member 1 email", "Member 2 name", "Member 2 email"],
        ["Comets", "Ravi Kumar", "ravi@example.com", "Asha Rao", "asha.rao@example.com"],
    ]), by=organiser)
    assert len(report.problems) == 1 and "asha.rao@example.com" in report.problems[0] or "Asha Rao" in report.problems[0]
    assert list(ideathon.teams.values_list("name", flat=True)) == ["Rockets"]
    assert ideathon.registrations.count() == 1 and not Person.objects.filter(email="ravi@example.com").exists()
