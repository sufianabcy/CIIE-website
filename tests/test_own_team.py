"""My team: what somebody who takes part does with their own team at an event that isn't a hackathon."""

import pytest
from django.urls import reverse
from django.utils import timezone

from events.models import Event, Question
from people.models import Person
from registrations.models import Registration
from registrations.services import add_person
from teams.models import Room, Team
from teams.selectors import membership_of
from teams.services import join, new_team, set_rules
from tests.signing_up import new_team as boxes

Source = Registration.Source


@pytest.fixture
def ideathon(make_event):
    return make_event(kind="ideathon", title="Idea Sprint", kl_only=False, teams=(2, 3))


@pytest.fixture
def place_of(ideathon, make_person):
    def make(name, **details):
        person = make_person(full_name=name, email=f"{name.split()[0].lower()}@example.com", **details)
        return add_person(ideathon, person, source=Source.IMPORT, by=None).registration

    return make


@pytest.fixture
def rockets(ideathon, place_of):
    """Asha leads Rockets, with Ravi."""
    team, asha, ravi = new_team(ideathon, "Rockets"), place_of("Asha Rao"), place_of("Ravi Kumar")
    join(asha, team)
    join(ravi, team)
    return team, asha, ravi


@pytest.fixture
def page_of(client, ideathon):
    """The page of whoever has this place, or what it says after they sent something."""

    def look(place, form="", **data):
        client.force_login(place.person)
        if not form:
            return client.get(reverse("own_team", args=[ideathon.slug])).content.decode()
        return client.post(reverse(f"own_team_{form}", args=[ideathon.slug]), data, follow=True).content.decode()

    return look


def names(team):
    return [member.registration.person.full_name for member in team.members.order_by("-is_leader", "pk")]


def close_sign_up(event):
    event.registration_enabled = False
    event.save()


def test_starting_a_team(ideathon, place_of, page_of):
    """While people can sign up, whoever is named gets a place with it; after that they need one already."""
    asha, ravi = place_of("Asha Rao"), place_of("Ravi Kumar")
    page = page_of(asha)
    assert "You're not in a team yet" in page and "they need your email, asha@example.com." in page
    assert "Teammates without a place at this event get one with it, and an email." in page
    assert "Teams here have 2 to 3 members, including you. This team would have 1." in page_of(asha, "start", **boxes("Rockets"))
    page = page_of(asha, "start", **boxes("Rockets", "ravi@example.com", "neha@example.com"))
    assert "neha@example.com is new here, so give their name too." in page and 'value="Rockets"' in page and not Team.objects.exists()
    page = page_of(asha, "start", **boxes("Rockets", "ravi@example.com", ("neha@example.com", "Neha Joshi")))
    assert "Rockets is ready, and you lead it." in page and "Add a teammate" not in page  # three is the most here
    assert names(Team.objects.get()) == ["Asha Rao", "Ravi Kumar", "Neha Joshi"]
    assert "Make leader" in page and "Make leader" not in page_of(ravi)


def test_after_sign_up_teammates_need_a_place(ideathon, place_of, page_of):
    asha, _ = place_of("Asha Rao"), place_of("Ravi Kumar")
    close_sign_up(ideathon)
    assert "Sign-up is closed, so your teammates need a place at this event already." in page_of(asha)
    page = page_of(asha, "start", **boxes("Rockets", ("neha@example.com", "Neha Joshi")))
    assert "Nobody with neha@example.com has a place at this event yet. They need one before they can join your team." in page
    assert not Person.objects.filter(email="neha@example.com").exists()
    assert "Rockets is ready, and you lead it." in page_of(asha, "start", **boxes("Rockets", "ravi@example.com"))


def test_the_leader_adds_a_teammate(ideathon, rockets, place_of, page_of):
    team, asha, ravi = rockets
    other = new_team(ideathon, "Comets")
    join(place_of("Kiran Das", student_id="2300011114"), other)
    assert "2300011114 is already in a team." in page_of(asha, "add", **{"mate-who": "2300011114"})
    assert "Give their KL ID or email." in page_of(asha, "add")
    page_of(ravi, "add", **{"mate-who": "neha@example.com", "mate-name": "Neha"})  # not the leader
    assert names(team) == ["Asha Rao", "Ravi Kumar"]
    page = page_of(asha, "add", **{"mate-who": "neha@example.com", "mate-name": "Neha Joshi"})
    assert "Neha Joshi is in your team now." in page and names(team) == ["Asha Rao", "Ravi Kumar", "Neha Joshi"]
    assert "Add a teammate" not in page_of(asha, "add", **{"mate-who": "dev@example.com", "mate-name": "Dev"})  # three is the most here
    assert team.members.count() == 3


def test_taking_someone_out_handing_over_and_leaving(rockets, place_of, page_of):
    team, asha, ravi = rockets
    member = membership_of(ravi).pk
    assert "Teams here need at least 2 members." in page_of(asha, "change", action="remove", member=member)
    neha = place_of("Neha Joshi")
    join(neha, team)
    assert "Neha Joshi is not in your team any more." in page_of(asha, "change", action="remove", member=membership_of(neha).pk)
    assert "Only your team&#x27;s leader can change its members." in page_of(ravi, "change", action="lead", member=member)
    assert "Ravi Kumar leads your team now." in page_of(asha, "change", action="lead", member=member)
    assert names(team) == ["Ravi Kumar", "Asha Rao"]
    page = page_of(ravi, "change", action="leave")
    assert "You left Rockets. You still have your place." in page and "You're not in a team yet" in page and names(team) == ["Asha Rao"]
    assert "Your team needs 1 more person." in page_of(asha)
    page_of(asha, "change", action="leave")
    assert not Team.objects.exists() and Registration.objects.filter(status="confirmed").count() == 3


def test_a_team_with_only_a_number_gets_a_name(rockets, page_of):
    team, asha, ravi = rockets
    assert "Give your team a name" not in page_of(asha)
    Team.objects.filter(pk=team.pk).update(name="Team 7", number="7")
    assert "Give your team a name" in page_of(asha) and "Give your team a name" not in page_of(ravi)
    assert "Your team is called Bolts now." in page_of(asha, "change", action="rename", name="Bolts")


def test_locked_teams_can_only_be_looked_at(ideathon, rockets, place_of, page_of):
    team, asha, ravi = rockets
    alone = place_of("Meera Iyer")
    set_rules(ideathon, people_make_teams=False)
    page = page_of(asha)
    assert "The organisers have locked teams." in page and "Take out" not in page and "Leave this team" not in page and "cancel my place" not in page
    for form, data in (("add", {"mate-who": "meera@example.com"}), ("change", {"action": "leave"}),
                         ("change", {"action": "remove", "member": membership_of(ravi).pk})):
        page_of(asha, form, **data)
    page_of(alone, "start", **boxes("Comets", "ravi@example.com"))
    assert names(team) == ["Asha Rao", "Ravi Kumar"] and Team.objects.count() == 1
    page = page_of(alone)
    assert "The organisers have locked teams. Ask the organisers to put you in one." in page and "I can't come: cancel my place" in page


def test_what_the_team_does_and_where_shows_too(ideathon, rockets, page_of):
    team, asha, _ = rockets
    assert "About your team" not in page_of(asha)
    team.project_title, team.room = "Shade on the way", Room.objects.create(event=ideathon, name="C101")
    team.save()
    page = page_of(asha)
    assert "About your team" in page and "Shade on the way" in page and "C101" in page


def test_the_page_is_for_people_with_a_place(client, ideathon, rockets, make_event, make_person):
    _, asha, _ = rockets
    url = reverse("own_team", args=[ideathon.slug])
    assert client.get(url).status_code == 302  # to the sign-in page
    client.force_login(make_person())
    assert client.get(url).status_code == 404 and client.post(reverse("own_team_change", args=[ideathon.slug]), {"action": "leave"}).status_code == 404
    client.force_login(asha.person)
    assert client.post(reverse("own_team_change", args=[ideathon.slug]), {"action": "fly"}).status_code == 404
    # A hackathon keeps its own page, and an old link to that one leads here.
    hack = make_event(kind="hackathon", title="Hack")
    add_person(hack, asha.person, source=Source.IMPORT, by=None)
    assert client.get(reverse("own_team", args=[hack.slug])).status_code == 404
    assert client.get(reverse("my_hackathon", args=[ideathon.slug]))["Location"] == url
    Event.objects.filter(pk=ideathon.pk).update(status="draft")
    assert client.get(url).status_code == 404


# --- Their own answers -----------------------------------------------------------------------------


@pytest.fixture
def questions(ideathon):
    return [Question.objects.create(event=ideathon, key=key, label=label, kind=kind, options=options, required=required, position=n)
            for n, (key, label, kind, options, required) in enumerate([
                ("food", "What do you eat?", "choice", ["Veg", "Non-veg"], True), ("classes", "Which classes?", "multi_choice", ["Drawing", "Code"], False),
                ("first", "Your first ideathon?", "yes_no", [], True), ("age", "Your age", "number", [], False)])]


def test_somebody_who_was_added_answers_the_questions_later(client, ideathon, questions, rockets, page_of):
    _, asha, _ = rockets
    assert "2 questions for you" in page_of(asha)
    url = reverse("my_answers", args=[ideathon.slug])
    assert "What do you eat?" in client.get(url).content.decode()
    assert "This field is required." in client.post(url, {"q_food": "Veg"}).content.decode()
    done = client.post(url, {"q_food": "Veg", "q_first": "yes", "q_classes": ["Code"], "q_age": "20"})
    assert done["Location"] == reverse("own_team", args=[ideathon.slug]) and "questions for you" not in page_of(asha)
    asha.refresh_from_db()
    assert asha.answers == {"food": "Veg", "first": "yes", "classes": ["Code"], "age": "20"}
    # What they answered is there again, and can be taken back.
    page = client.get(url).content.decode()
    assert '<option value="Veg" selected>' in page and '<option value="yes" selected>' in page and 'value="20"' in page and page.count(" checked") == 1
    client.post(url, {"q_food": "Non-veg", "q_first": "yes"})
    asha.refresh_from_db()
    assert asha.answers == {"food": "Non-veg", "first": "yes"}


def test_answers_from_a_sheet_show_in_the_boxes_too(client, ideathon, questions, rockets):
    """Older sheets saved what was in the cell as it was."""
    _, asha, _ = rockets
    Registration.objects.filter(pk=asha.pk).update(answers={"first": "Yes", "classes": "drawing, code", "food": "Fish"})
    client.force_login(asha.person)
    page = client.get(reverse("my_answers", args=[ideathon.slug])).content.decode()
    assert '<option value="yes" selected>' in page and page.count(" checked") == 2 and "Fish" not in page


def test_an_answer_to_a_hidden_question_stays(client, ideathon, questions, rockets):
    _, asha, _ = rockets
    Registration.objects.filter(pk=asha.pk).update(answers={"food": "Veg", "age": "20"})
    Question.objects.filter(key="age").update(is_hidden=True)
    client.force_login(asha.person)
    client.post(reverse("my_answers", args=[ideathon.slug]), {"q_food": "Non-veg", "q_first": "no"})
    asha.refresh_from_db()
    assert asha.answers == {"food": "Non-veg", "first": "no", "age": "20"}


def test_answers_can_only_be_read_once_the_event_has_started(client, ideathon, questions, rockets):
    _, asha, ravi = rockets
    Registration.objects.filter(pk=asha.pk).update(answers={"food": "Veg", "first": "yes"})
    Event.objects.filter(pk=ideathon.pk).update(starts_at=timezone.now())
    client.force_login(asha.person)
    url = reverse("my_answers", args=[ideathon.slug])
    page = client.post(url, {"q_food": "Non-veg", "q_first": "no"}).content.decode()
    assert "The event has started, so these can&#x27;t change any more." in page or "The event has started, so these can't change any more." in page
    assert "Veg" in page and "No answer" in page and "<form class=\"form-card\"" not in page
    asha.refresh_from_db()
    assert asha.answers["food"] == "Veg"


def test_no_questions_no_page(client, ideathon, rockets):
    _, asha, _ = rockets
    client.force_login(asha.person)
    assert client.get(reverse("my_answers", args=[ideathon.slug]))["Location"] == reverse("own_team", args=[ideathon.slug])
