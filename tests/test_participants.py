"""The pages where organisers look after who takes part: the list, one person, adding someone, the ticked people, and what
everybody answered at sign-up."""

import re

import pytest
from django.urls import reverse
from django.utils import timezone

from access.services import change_job, give_job
from checkin.services import check_in
from events.models import Question
from hackathon.models import Team
from mailer.models import OutboxEmail
from people.models import Person
from registrations.models import Registration
from registrations.services import add_person, register
from teams.services import join, new_team

pytestmark = pytest.mark.django_db


@pytest.fixture
def ideathon(make_event, organiser):
    event = make_event(kind="ideathon", title="Idea Sprint", kl_only=False, team_size_min=1, team_size_max=3)
    give_job(event, organiser, "organiser")
    return event


@pytest.fixture
def session(make_event, organiser):
    event = make_event(kind="session", title="Git Basics")
    give_job(event, organiser, "organiser")
    return event


@pytest.fixture
def place(make_person, organiser):
    """Somebody with a place at an event, and a team if one is named."""

    def make(event, name, team="", **details):
        given = register(event=event, person=make_person(full_name=name, **details), source="import", created_by=organiser)[0]
        if team:
            join(given, Team.objects.filter(event=event, name=team).first() or new_team(event, team))
        return given

    return make


@pytest.fixture
def ask(client, organiser):
    """Pages of an event for its organiser: ask("participants", event, …) opens one, and with data it sends that."""
    client.force_login(organiser)

    def go(page, event, *args, data=None, **search):
        url = reverse(page, args=[event.slug, *args])
        return client.post(url, data, follow=True) if data is not None else client.get(url, search)

    return go


def said(answer) -> list[str]:
    return [str(message) for message in answer.context["messages"]]


def words(answer) -> str:
    """What the page says between its menu and its footer, without the code."""
    page = re.search(r"<main.*?</main>", answer.content.decode(), re.S)[0]
    return " ".join(re.sub(r"<[^>]+>", " ", page).split())


def teams_of(event) -> dict:
    return {team.name: sorted(team.members.values_list("registration__person__full_name", flat=True)) for team in event.teams.order_by("name")}


# --- The list ----------------------------------------------------------------------------------------


def test_everyone_with_their_team(ask, ideathon, place):
    place(ideathon, "Asha Rao", "Rockets", student_id="2300011111")
    place(ideathon, "Ravi Kumar", "Rockets", institution="VIT-AP")
    place(ideathon, "meera iyer")
    page = words(ask("participants", ideathon))
    assert "People (3)" in page and "2300011111 · Rockets, leader" in page and "VIT-AP · Rockets" in page
    assert page.index("Asha Rao") < page.index("meera iyer") < page.index("Ravi Kumar")  # by name, whatever the capitals
    assert "Everyone 3 Not in a team 1" in page and "Answers missing" not in page
    alone = ask("participants", ideathon, show="no_team")
    assert [somebody.person.full_name for somebody in alone.context["people"]] == ["meera iyer"]
    assert len(ask("participants", ideathon, show="nonsense").context["people"]) == 3


def test_a_session_has_no_teams_on_its_pages(ask, session, place):
    asha = place(session, "Asha Rao")
    for page in (ask("participants", session), ask("participant", session, asha.pk), ask("participant_add", session),
                 ask("participants_ticked", session, data={"ids": asha.pk, "do": "remove"})):
        assert page.status_code == 200 and "team" not in words(page).lower()
    assert ask("participants_ticked", session, data={"ids": asha.pk, "do": "team"}).status_code == 404


def test_nobody_yet(ask, ideathon):
    assert "Nobody has a place yet People can sign up on the event's page. You can add them here too." in words(ask("participants", ideathon))
    ideathon.registration_enabled = False
    ideathon.save()
    assert "Nobody can sign up right now. You can add people here." in words(ask("participants", ideathon))


def test_an_organiser_who_may_not_change_people_only_looks(ask, ideathon, organiser, place):
    asha = place(ideathon, "Asha Rao")
    change_job(ideathon.jobs.get(person=organiser), switches={"edit_teams": False})
    page = ask("participants", ideathon)
    assert "Asha Rao" in words(page) and "Add someone" not in words(page)
    assert 'name="ids"' not in page.content.decode() and reverse("participant", args=[ideathon.slug, asha.pk]) not in page.content.decode()
    for name, args in (("participant_add", []), ("participant_new", []), ("participant", [asha.pk]), ("participant_details", [asha.pk])):
        assert ask(name, ideathon, *args).status_code == 403
    assert ask("participants_ticked", ideathon, data={"ids": asha.pk, "do": "remove", "sure": 1}).status_code == 403


def test_these_pages_are_only_for_the_people_of_this_event(ask, client, ideathon, session, place, make_person):
    elsewhere = place(session, "Asha Rao")
    assert ask("participant", ideathon, elsewhere.pk).status_code == 404
    assert said(ask("participants_ticked", ideathon, data={"ids": elsewhere.pk, "do": "remove", "sure": 1})) == ["Tick at least one person."]
    elsewhere.refresh_from_db()
    assert elsewhere.is_confirmed
    client.force_login(make_person())
    assert client.get(reverse("participants", args=[ideathon.slug])).status_code == 403


def test_a_hackathon_keeps_its_own_pages(ask, client, make_event, organiser, place, ideathon):
    hack = make_event(kind="hackathon")
    give_job(hack, organiser, "organiser")
    asha, ravi = place(hack, "Asha Rao"), place(ideathon, "Ravi Kumar")
    assert ask("participants", hack).url == reverse("hackathon_manage_students", args=[hack.slug])
    for name, args in (("participant_add", []), ("participant", [asha.pk])):
        assert ask(name, hack, *args).status_code == 404
    assert ask("hackathon_manage_students", ideathon).url == reverse("participants", args=[ideathon.slug])
    assert ask("hackathon_manage_student_edit", ideathon, ravi.pk).status_code == 404
    assert client.post(reverse("hackathon_manage_students_bulk", args=[ideathon.slug]), {"ids": ravi.pk, "do": "remove"}).status_code == 404


# --- Adding someone ----------------------------------------------------------------------------------


def test_someone_on_the_website_gets_a_place(ask, ideathon, organiser, make_person, django_capture_on_commit_callbacks):
    asha = make_person(full_name="Asha Rao", student_id="2300011111", email="asha@example.com")
    assert "Asha Rao" in words(ask("participant_add", ideathon, q="2300011111"))
    with django_capture_on_commit_callbacks(execute=True):
        page = ask("participant_add", ideathon, data={"person": asha.pk})
    added = ideathon.registrations.get()
    assert (added.person, added.source, added.created_by) == (asha, Registration.Source.IMPORT, organiser)
    assert page.redirect_chain[-1][0] == reverse("participant", args=[ideathon.slug, added.pk]) and said(page) == ["Asha Rao has a place now."]
    assert OutboxEmail.objects.get().to_email == "asha@example.com"
    assert "Has a place" in words(ask("participant_add", ideathon, q="asha"))
    assert said(ask("participant_add", ideathon, data={"person": asha.pk})) == ["Asha Rao has a place here already."]


def test_the_sign_up_link_only_while_people_can_sign_up(ask, ideathon):
    link = f"http://testserver/e/{ideathon.slug}/"
    assert link in ask("participant_add", ideathon).content.decode()
    ideathon.registration_enabled = False
    ideathon.save()
    assert link not in ask("participant_add", ideathon).content.decode()


def test_someone_new(ask, ideathon, session):
    """At an event without teams the page comes back for the next one."""
    page = ask("participant_new", ideathon, data={"d-f_name": "Neha Joshi", "d-f_email": "neha@example.com", "d-f_institution": "VIT-AP"})
    neha = Person.objects.get(email="neha@example.com")
    assert neha.institution == "VIT-AP" and page.redirect_chain[-1][0] == reverse("participant", args=[ideathon.slug, neha.registrations.get().pk])
    page = ask("participant_new", session, data={"d-f_name": "Ravi Kumar", "d-f_student_id": "2300011112"})
    assert Person.objects.get(student_id="2300011112").email == "2300011112@kluniversity.in"
    assert page.redirect_chain[-1][0] == reverse("participant_add", args=[session.slug]) and said(page) == ["Ravi Kumar has a place now."]


def test_what_was_searched_is_filled_in_for_someone_new(ask, ideathon):
    filled = lambda q: {box.name: box.value() for box in ask("participant_new", ideathon, q=q).context["form"] if box.value()}  # noqa: E731
    assert filled("2300011111") == {"f_student_id": "2300011111"} and filled("a@b.in") == {"f_email": "a@b.in"} and filled("Asha") == {"f_name": "Asha"}


def test_someone_new_needs_a_name_and_an_id_or_an_email(ask, ideathon, make_person):
    page = ask("participant_new", ideathon, data={"d-f_name": "Asha Rao"})
    assert "Give their email or their KL ID." in words(page) and "(optional)" not in words(page).split("More about them")[0]
    make_person(full_name="Ravi Kumar", email="ravi@example.com", student_id="2300011112")
    page = ask("participant_new", ideathon, data={"d-f_name": "Asha Rao", "d-f_student_id": "2300011111", "d-f_email": "ravi@example.com"})
    assert "whose KL ID is 2300011112" in words(page).replace("&#x27;", "'")
    page = ask("participant_new", ideathon, data={"d-f_name": "Asha Rao", "d-f_student_id": "2300011111", "d-f_phone": "12"})
    assert page.context["more_open"] and not ideathon.registrations.exists()


# --- One person --------------------------------------------------------------------------------------


def test_what_a_persons_page_says(ask, ideathon, organiser, place, make_person):
    asha, ravi = place(ideathon, "Asha Rao", "Rockets", student_id="2300011111", phone="9876543210"), place(ideathon, "Ravi Kumar", "Rockets")
    page = words(ask("participant", ideathon, asha.pk))
    today = timezone.localdate().strftime("%-d %b %Y")
    assert f"Added by Organiser One on {today}." in page and "Rockets Leader With Ravi Kumar" in page and "Phone 9876543210" in page
    assert "Here since" not in page
    check_in(asha, by=organiser, method="manual")
    assert "Here since" in words(ask("participant", ideathon, asha.pk))
    meera = register(event=ideathon, person=make_person(full_name="Meera Iyer"))[0]
    assert f"Signed up on {today}." in words(ask("participant", ideathon, meera.pk))
    mate = add_person(ideathon, make_person(full_name="Kiran Das"), source=Registration.Source.ONLINE, by=meera.person).registration
    assert f"Signed up by Meera Iyer, with their team, on {today}." in words(ask("participant", ideathon, mate.pk))
    door = add_person(ideathon, make_person(full_name="Imran Khan"), source=Registration.Source.WALK_IN, by=organiser).registration
    assert f"Came in at the door on {today}." in words(ask("participant", ideathon, door.pk))
    assert ravi.is_in_a_team


def test_changing_their_details(ask, ideathon, place, make_person):
    asha = place(ideathon, "Asha Rao", email="asha@example.com")
    form = {"d-f_name": "Asha K Rao", "d-f_phone": "98765 43210", "d-f_student_id": "2300011111", "d-f_email": "other@example.com"}
    page = ask("participant_details", ideathon, asha.pk, data=form)
    asha.person.refresh_from_db()
    assert said(page) == ["Saved Asha K Rao."]
    assert (asha.person.full_name, asha.person.student_id, asha.person.email) == ("Asha K Rao", "2300011111", "asha@example.com")  # only an admin changes an email
    make_person(full_name="Ravi Kumar", student_id="2300011112")
    page = ask("participant_details", ideathon, asha.pk, data={**form, "d-f_student_id": "2300011112"})
    assert "Someone already uses this KL ID: Ravi Kumar" in words(page)


@pytest.mark.parametrize(("details", "job", "why"), [
    ({"kl_verified_at": timezone.now()}, "", "They proved this KL ID with a code"),
    ({"is_staff": True}, "", "They help at events"),
    ({"kind": "faculty"}, "", "They help at events"),
    ({}, "volunteer", "They help at events"),
])
def test_only_an_admin_changes_a_kl_id_that_opens_more_than_a_place(ask, client, ideathon, place, admin_user, details, job, why):
    """A code goes to the address of a KL ID, so whoever writes another ID there could sign in as this person."""
    asha = place(ideathon, "Asha Rao", student_id="2300011111", **details)
    if job:
        give_job(ideathon, asha.person, job)
    form = {"d-f_name": "Asha Rao", "d-f_student_id": "2300099999"}
    assert why in words(ask("participant_details", ideathon, asha.pk))
    ask("participant_details", ideathon, asha.pk, data=form)
    asha.person.refresh_from_db()
    assert asha.person.student_id == "2300011111"
    client.force_login(admin_user)
    client.post(reverse("participant_details", args=[ideathon.slug, asha.pk]), {**form, "d-f_email": asha.person.email})
    asha.person.refresh_from_db()
    assert asha.person.student_id == "2300099999"


# --- The ticked people -------------------------------------------------------------------------------


def test_the_ticked_people_get_a_team(ask, ideathon, place):
    asha, ravi, meera, kiran = place(ideathon, "Asha Rao", "Rockets"), place(ideathon, "Ravi Kumar"), place(ideathon, "Meera Iyer"), place(ideathon, "Kiran Das")
    rockets = ideathon.teams.get()
    page = ask("participants_ticked", ideathon, data={"ids": [ravi.pk, meera.pk], "do": "team"})
    assert "A team for 2 people" in words(page) and "Meera Iyer and Ravi Kumar." in words(page) and "Rockets (1 person)" in words(page)
    assert "Only take them out" not in words(page) and teams_of(ideathon) == {"Rockets": ["Asha Rao"]}  # it only asks

    sure = {"ids": [ravi.pk, meera.pk], "do": "team", "sure": 1}
    assert "Choose a team, or type a name for a new one." in words(ask("participants_ticked", ideathon, data=sure))
    assert "Another team already has the name" in words(ask("participants_ticked", ideathon, data={**sure, "new_name": "rockets"}))
    page = ask("participants_ticked", ideathon, data={**sure, "team": rockets.pk})
    assert said(page) == ["2 people are in Rockets now."] and page.redirect_chain[-1][0] == reverse("participants", args=[ideathon.slug])
    full = ask("participants_ticked", ideathon, data={"ids": kiran.pk, "do": "team", "sure": 1, "team": rockets.pk})
    assert "Rockets has 3 members; teams here have at most 3, so 1 more won't fit." in words(full).replace("&#x27;", "'")
    assert said(ask("participants_ticked", ideathon, data={"ids": [asha.pk, kiran.pk], "do": "team", "sure": 1, "new_name": " Comets "})) == ["2 people are in Comets now."]
    assert teams_of(ideathon) == {"Comets": ["Asha Rao", "Kiran Das"], "Rockets": ["Meera Iyer", "Ravi Kumar"]}


def test_from_someones_page_and_back(ask, ideathon, place):
    asha = place(ideathon, "Asha Rao", "Rockets")
    page = ask("participants_ticked", ideathon, data={"ids": asha.pk, "do": "team", "from": "person"})
    their_page = reverse("participant", args=[ideathon.slug, asha.pk])
    assert "A team for Asha Rao" in words(page) and their_page in page.content.decode()
    page = ask("participants_ticked", ideathon, data={"ids": asha.pk, "do": "no_team", "from": "person", "sure": 1})
    assert page.redirect_chain[-1][0] == their_page
    assert said(page) == ["Asha Rao is not in a team any more.", "Nobody is in Rockets any more. You can delete it on the Teams page."]


def test_removing_people(ask, ideathon, organiser, place):
    asha, ravi, meera = place(ideathon, "Asha Rao", "Rockets"), place(ideathon, "Ravi Kumar", "Rockets"), place(ideathon, "Meera Iyer")
    check_in(meera, by=organiser, method="manual")
    page = ask("participants_ticked", ideathon, data={"ids": [asha.pk, ravi.pk, meera.pk], "do": "remove"})
    assert "Remove 3 people?" in words(page) and "They lose their place and leave their team." in words(page)
    assert ideathon.registrations.filter(status="confirmed").count() == 3
    page = ask("participants_ticked", ideathon, data={"ids": [asha.pk, ravi.pk, meera.pk], "do": "remove", "sure": 1})
    assert said(page) == ["2 of 3 people left the event.", "Meera Iyer was already marked as here, so they keep their place.",
                          "Nobody is in Rockets any more. You can delete it on the Teams page."]
    assert [left.person.full_name for left in ideathon.registrations.filter(status="confirmed")] == ["Meera Iyer"]
    assert said(ask("participants_ticked", ideathon, data={"ids": meera.pk, "do": "remove", "sure": 1})) == ["Meera Iyer was already marked as here, so they keep their place."]


def test_many_ticked_people_are_not_all_named(ask, ideathon, place):
    ids = [place(ideathon, f"Student {n:02}").pk for n in range(1, 16)]
    page = words(ask("participants_ticked", ideathon, data={"ids": ids, "do": "remove"}))
    assert "Student 12 and 3 more." in page and "Student 13" not in page


def test_nothing_happens_without_a_tick_or_by_a_link(ask, client, ideathon):
    assert said(ask("participants_ticked", ideathon, data={"do": "remove", "sure": 1})) == ["Tick at least one person."]
    assert ask("participants_ticked", ideathon, data={"do": "nonsense"}).status_code == 404
    assert client.get(reverse("participants_ticked", args=[ideathon.slug])).status_code == 405


def test_an_admin_can_remove_everyone(client, ideathon, admin_user, place):
    place(ideathon, "Asha Rao", "Rockets"), place(ideathon, "Dr. Sita", kind="faculty")
    client.force_login(admin_user)
    url = reverse("hackathon_manage_students_clear", args=[ideathon.slug])
    assert "Remove everyone and all teams" in words(client.get(url)) and "2 people" in words(client.get(url))
    page = client.post(url, {"confirm": "remove all"}, follow=True)
    assert page.redirect_chain[-1][0] == reverse("participants", args=[ideathon.slug]) and said(page) == ["Everyone was removed, and every team."]
    assert not ideathon.registrations.exists() and not ideathon.teams.exists() and Person.objects.filter(full_name="Dr. Sita").exists()


# --- What everybody answered -------------------------------------------------------------------------


@pytest.fixture
def questions(ideathon):
    for n, (key, label, kind, options, required) in enumerate([
        ("food", "What do you eat?", "choice", ["Veg", "Non-veg"], True), ("classes", "Which classes?", "multi_choice", ["Drawing", "Code"], False),
        ("first", "First time?", "yes_no", [], False), ("age", "How old are you?", "number", [], False),
        ("bother", "What bothers you?", "long_text", [], False), ("work", "A link to your work", "link", [], False),
    ]):
        Question.objects.create(event=ideathon, key=key, label=label, kind=kind, options=options, required=required, position=n)
    Question.objects.create(event=ideathon, key="old", label="An old question", is_hidden=True, position=9)


@pytest.fixture
def answered(ideathon, questions, make_person):
    """Seven people who answered, and one whom somebody added."""
    for n in range(7):
        register(event=ideathon, person=make_person(full_name=f"Student {n}"), answers={
            "food": "Veg" if n < 5 else "Non-veg", "classes": ["Drawing", "Code"] if n < 2 else ["Code"], "first": "yes" if n else "no",
            "age": str(18 + n % 2), "bother": f"Thing <{n}>",
            **({"work": "https://example.com/mine"} if n == 1 else {"work": "javascript:alert(1)"} if n == 2 else {}),
        })
    return register(event=ideathon, person=make_person(full_name="Fatima Sheikh"), source="import")[0]


def test_the_answers_question_by_question(ask, ideathon, answered):
    page = ask("event_answers", ideathon)
    counts = {tally.question.key: tally.counts for tally in page.context["tallies"]}
    assert counts == {
        "food": [("Veg", 5, 71), ("Non-veg", 2, 29)], "classes": [("Drawing", 2, 29), ("Code", 7, 100)], "first": [("Yes", 6, 86), ("No", 1, 14)],
        "age": [("18", 4, 57), ("19", 3, 43)], "bother": [], "work": [],
    }
    text = words(page)
    assert "7 of 8 answered, and could pick more than one" in text and "An old question" not in text and "Show all 7" in text
    assert "Thing &lt;0&gt; Student 0" in text and "1 person still has to answer" in text
    html = page.content.decode()
    assert '<a href="https://example.com/mine" target="_blank" rel="noopener nofollow">' in html and 'href="javascript:' not in html
    who = ask("participants", ideathon, show="unanswered")
    assert [somebody.person.full_name for somebody in who.context["people"]] == ["Fatima Sheikh"] and "Answers missing 1" in words(who)
    theirs = words(ask("participant", ideathon, answered.pk))
    assert "1 answer is missing. They can do it on My events." in theirs and "What do you eat? No answer" in theirs


def test_the_answers_are_for_who_asks_or_downloads_them(ask, ideathon, organiser, answered):
    job = ideathon.jobs.get(person=organiser)
    change_job(job, switches={"edit_event": False})
    assert ask("event_answers", ideathon).status_code == 200 and "Change the questions" not in words(ask("event_answers", ideathon))
    change_job(job, switches={"download": False})
    assert ask("event_answers", ideathon).status_code == 403
    assert "What do you eat?" not in words(ask("participant", ideathon, answered.pk)) and "Answers missing" not in words(ask("participants", ideathon))


def test_an_event_without_questions_has_no_such_page(ask, session, ideathon):
    assert ask("event_answers", session).status_code == 404
    assert "This event asks nothing at sign-up besides a name and an ID." in words(ask("event_answers", ideathon))
