"""The emails to whoever takes part in an event: who gets one, what it says, and where its buttons lead."""

import re

import pytest
from django.urls import reverse

from events.models import Question
from mailer.letters import Button, Facts, send_letter
from mailer.models import OutboxEmail
from people.models import Person
from registrations.models import Registration
from registrations.notify import notify_signed_up, send_invite
from registrations.services import add_person, register
from teams.services import TeamError
from teams.signup import TEAMS_WORTH, bring_teammate, register_team

SITE = "http://localhost:8000"


@pytest.fixture
def ideathon(make_event):
    return make_event(kind="ideathon", title="Idea Sprint", slug="idea-sprint", kl_only=False, venue="Main hall", team_size_min=1, team_size_max=4)


def letter_to(email) -> OutboxEmail:
    return OutboxEmail.objects.exclude(kind="code").get(to_email=email)


def test_a_letter_says_the_same_in_both_versions(make_person):
    """The plain one shows names as they are, and the other one never takes them for HTML."""
    person = make_person(full_name="Siobhan O'Brien", email="s@example.com")
    assert send_letter(person, "Hello", "Rust & Go\n<b>tonight</b>", "", Facts([]), Facts([("Team", "O'Neill & Sons")]), Button("My team", "/me/"))
    mail = letter_to("s@example.com")
    assert mail.subject == "[KL-CIIE] Hello"
    assert mail.text_body == ("Hi Siobhan O'Brien,\n\nRust & Go\n<b>tonight</b>\n\nTeam: O'Neill & Sons\n\nMy team: http://localhost:8000/me/\n\n"
                              "KL-CIIE student team\nQuestions: klciie@kluniversity.in\n")
    page = mail.html_body
    assert "Hi Siobhan O&#x27;Brien," in page and "Rust &amp; Go<br>&lt;b&gt;tonight&lt;/b&gt;" in page and "O&#x27;Neill &amp; Sons" in page
    assert 'href="http://localhost:8000/me/"' in page and page.count("<table") == 1


def test_nobody_to_send_a_letter_to(make_person):
    assert not send_letter(make_person(email=None, student_id="2300011111"), "Hello", "Hi")
    assert not OutboxEmail.objects.exists()


@pytest.mark.parametrize(("kind", "says"), [
    ("session", None), ("ideathon", None), ("pitching", None),
    ("hackathon", ["/me/hackathon/rust-and-go/", "your team, your room", "There's no pass"]), ("normal", ["/pass/", "Your pass code: "]),
])
def test_signing_up_is_only_emailed_where_there_is_something_to_keep(make_event, make_person, kind, says):
    """A pass, or the page that shows the room later. Everywhere else the website says it right away."""
    place, _ = register(event=make_event(kind=kind, slug="rust-and-go", kl_only=False), person=make_person(email="asha@example.com"))
    assert notify_signed_up(place) == bool(says) == OutboxEmail.objects.exists() == bool(place.added_email_at)
    assert all(part in letter_to("asha@example.com").text_body for part in says or [])


def test_a_teammate_from_another_college_gets_all_the_way_in(ideathon, make_person, visitor, django_capture_on_commit_callbacks):
    """The letter names their leader, their own address and what is left to answer, and its button leads to their team."""
    Question.objects.create(event=ideathon, key="food", label="Veg or not?", kind=Question.Kind.SHORT_TEXT, required=True)
    asha = make_person(full_name="Asha Rao", email="asha@example.com")
    with django_capture_on_commit_callbacks(execute=True):
        register_team(ideathon, asha, "Rockets", [{"name": "Neha Joshi", "email": "neha@vitap.example"}], {"food": "Veg"})
    assert OutboxEmail.objects.get().to_email == "neha@vitap.example"  # the leader needs none
    text = letter_to("neha@vitap.example").text_body
    assert "Asha Rao added you to their team at Idea Sprint." in text
    assert "Team: Rockets\nMembers: Asha Rao, Neha Joshi\nWhen: " in text and "Where: Main hall" in text
    assert f"My team: {SITE}/signin/code/?next=/e/idea-sprint/my-team/" in text
    assert "To sign in for the first time, type your email (neha@vitap.example) there." in text and "KL email" not in text
    assert f"The organisers have 1 question for you.\n\nAnswer: {SITE}/signin/code/?next=/e/idea-sprint/answers/" in text
    assert "Can't come? You can give your place back on the website." in text

    next_page = re.search(r"My team: \S+\?next=(\S+)", text)[1]
    assert f'name="next" value="{next_page}"' in visitor.browser.get(f"/signin/code/?next={next_page}").content.decode()
    visitor.ask_code("neha@vitap.example", next=next_page)
    assert visitor.type_code(next=next_page)["Location"] == next_page
    choose = visitor.browser.get(next_page)["Location"]
    assert choose == f"{reverse('password_change')}?next={next_page}"
    assert visitor.choose_password(next=next_page)["Location"] == next_page
    page = visitor.browser.get(next_page).content.decode()
    assert "Rockets" in page and "1 question for you" in page
    # The link in the letter still works when they are signed in already.
    assert visitor.browser.get(f"/signin/code/?next={next_page}")["Location"] == next_page


def test_someone_with_a_password_goes_straight_to_their_page(make_event, make_person, organiser, django_capture_on_commit_callbacks):
    ravi = make_person(full_name="Ravi Kumar", email="2300011112@kluniversity.in", student_id="2300011112")
    ravi.set_password("Correct-Horse-Battery-9")
    ravi.save()
    pitching, session = make_event(kind="pitching", title="Pitch Night", slug="pitch-night"), make_event(kind="session", title="Rust")
    with django_capture_on_commit_callbacks(execute=True):
        add_person(pitching, ravi, source=Registration.Source.IMPORT, by=organiser, tell=True)
        add_person(session, ravi, source=Registration.Source.IMPORT, by=organiser, tell=True)
    about_pitching, about_rust = OutboxEmail.objects.order_by("pk").values_list("text_body", flat=True)
    assert "You've been added to Pitch Night." in about_pitching and "Team:" not in about_pitching and "question" not in about_pitching
    assert f"My team: {SITE}/e/pitch-night/my-team/\n" in about_pitching
    assert "Sign in with your KL email (2300011112@kluniversity.in) and your password." in about_pitching
    assert f"My events: {SITE}/me/\n" in about_rust  # the event's own page looks the same for everyone


@pytest.mark.parametrize(("kind", "subject", "sees"), [
    ("hackathon", "sign in to see your team and marks", "your team, room and round timings, whether your marks are submitted for each round"),
    ("ideathon", "sign in to see your team and marks", "your team and round timings, whether your marks are submitted for each round"),
    ("session", "sign in to see your place", "when and where it is."),
])
def test_an_invite_says_what_the_event_has(make_event, make_person, kind, subject, sees):
    event = make_event(kind=kind, title="Big Day", kl_only=False)
    send_invite(register(event=event, person=make_person(email="asha@example.com"))[0])
    mail = letter_to("asha@example.com")
    assert mail.subject == f"[KL-CIIE] Big Day: {subject}" and f"see your place in Big Day: {sees}" in mail.text_body


def test_a_leader_cant_fill_the_event_with_names(ideathon, make_person):
    """Everyone they name gets an email, so there is an end to it. Whoever has a place already doesn't count."""
    asha, here_already = make_person(full_name="Asha Rao"), make_person(email="ravi@example.com")
    register(event=ideathon, person=here_already)
    leader = register_team(ideathon, asha, "Rockets", [])
    most = TEAMS_WORTH * ideathon.team_size_max
    for n in range(most):
        place = bring_teammate(leader, {"name": f"New {n}", "email": f"new{n}@example.com"}, may_add=True)
        place.team_membership.delete()  # they left again, and keep their place
    with pytest.raises(TeamError, match=f"You have signed up {most} people for this event already. one.more@example.com can sign up on the event"):
        bring_teammate(leader, {"name": "One More", "email": "one.more@example.com"}, may_add=True)
    assert not Person.objects.filter(email="one.more@example.com").exists()
    assert bring_teammate(leader, {"email": "ravi@example.com"}, may_add=True).person == here_already


def test_my_events_and_the_page_of_the_event_lead_to_the_questions(client, make_event, make_person, organiser):
    """At an event without teams there is no other page of theirs."""
    session = make_event(kind="session", title="Rust", kl_only=False)
    asha = make_person()
    client.force_login(asha)
    page = lambda: client.get(session.get_absolute_url()).content.decode()  # noqa: E731
    place = add_person(session, asha, source=Registration.Source.IMPORT, by=organiser).registration
    assert reverse("my_answers", args=[session.slug]) not in page()
    session.blocks = [*session.blocks, "questions"]
    session.save()
    Question.objects.create(event=session, key="food", label="Veg or not?", kind=Question.Kind.SHORT_TEXT, required=True)
    asked = "The organisers have 1 question for you"
    my_events = lambda: client.get(reverse("my_events")).content.decode()  # noqa: E731
    assert asked in page() and asked in my_events()
    place.answers = {"food": "Veg"}
    place.save()
    assert "Your answers from sign-up" in page() and asked not in page() and asked not in my_events()
