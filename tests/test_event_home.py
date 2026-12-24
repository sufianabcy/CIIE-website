"""The page of one event for whoever runs it: its stops in order, each with where it stands and what may be done there. Also the
list of events that leads to it."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from access.models import EventJob
from access.rules import Rights
from access.services import change_job, give_job
from attendance.services import add_list
from events.models import Event
from hackathon.services import allocate_teams
from home.cards import cards_for
from home.stops import coming_later, stops_of
from home.words import moment
from judging.models import Criterion, Round
from judging.rubric import decide
from judging.services import save_ratings
from registrations.services import register
from teams.models import Room, Team
from tests.ticking import tick_here

pytestmark = pytest.mark.django_db
Job, Status = EventJob.Job, Event.Status


@pytest.fixture
def run(make_event, organiser):
    """An event of this kind that the organiser runs: run("ideathon")."""

    def make(kind="session", *, by=organiser, switches=None, **details):
        event = make_event(kind=kind, title=f"{kind.title()} one", **details)
        give_job(event, by, Job.ORGANISER, switches=switches)
        return event

    return make


def stops(event, person) -> dict:
    return {stop.title: stop for stop in stops_of(event, Rights(person, event))}


def home_of(client, event) -> str:
    return client.get(reverse("event_home", args=[event.slug])).content.decode()


# --- Which stops an event has -------------------------------------------------------------------------


def test_the_stops_follow_what_the_event_has(run, organiser):
    first = ["The event's page", "Who does what", "People"]
    assert list(stops(run("session"), organiser)) == [*first, "Who came", "Report"]
    after = ["Judges and marks", "Who came", "Winners", "Report"]
    assert list(stops(run("ideathon"), organiser)) == [*first, "Questions at sign-up", "Teams", "Problems", "Ideas", *after]
    timed = ["Judges and marks", "Times", "Who came", "Winners", "Report"]
    assert list(stops(run("pitching"), organiser)) == [*first, "Teams", "Problems", "Ideas", *timed]
    assert list(stops(run("hackathon"), organiser)) == [*first, "Questions at sign-up", "Teams", "Problems", "Projects", "Rooms", *timed]
    # An event from before the kinds: a pass for everyone, and winners.
    assert list(stops(run("normal"), organiser)) == [*first, "Questions at sign-up", "Who came", "Winners", "Report"]


def test_what_the_website_cant_do_yet_is_said(run, client, organiser):
    event = run("session")
    assert coming_later(event) == ["Certificates", "Ask how it was"]
    client.force_login(organiser)
    assert "Coming to this page later: certificates, ask how it was." in home_of(client, event)


def test_every_link_on_the_page_opens(run, client, organiser, admin_user, make_person):
    """For every kind, by an admin and by organisers with all switches and with none."""
    helper = make_person()
    for kind in ("session", "ideathon", "pitching", "hackathon", "normal"):
        event = run(kind)
        give_job(event, helper, Job.ORGANISER, switches=dict.fromkeys(event.jobs.get().parts, False))
        for person in (admin_user, organiser, helper):
            client.force_login(person)
            shown = stops(event, person).values()
            for url in {stop.url for stop in shown if stop.url} | {url for stop in shown for _, url in stop.links}:
                answer = client.get(url)
                assert answer.status_code == 200 or (kind == "hackathon" and answer.status_code == 302), (kind, person.full_name, url, answer.status_code)
            assert client.get(reverse("event_home", args=[event.slug])).status_code == 200


def test_whoever_doesnt_run_the_event_has_no_such_page(run, client, make_person):
    event, page = run("ideathon"), reverse("event_home", args=["pitch-day-1"])
    volunteer, judge = make_person(), make_person()
    give_job(event, volunteer, Job.VOLUNTEER), give_job(event, judge, Job.JUDGE)
    for person in (volunteer, judge, make_person()):
        client.force_login(person)
        assert client.get(page).status_code == 403 and client.get(reverse("manage"))["Location"] == reverse("my_events")
    client.logout()
    assert reverse("signin") in client.get(page)["Location"]


def test_the_old_addresses_of_events_in_the_admin_lead_to_the_new_pages(run, client, organiser, make_person):
    event, old = run("ideathon"), "/admin/events/event/"
    client.force_login(organiser)
    assert client.get(old)["Location"] == reverse("manage") and client.get(f"{old}add/")["Location"] == reverse("event_new")
    assert client.get(f"{old}{event.pk}/change/")["Location"] == reverse("event_home", args=[event.slug])
    client.force_login(make_person())
    assert client.get(f"{old}{event.pk}/change/").status_code == 403  # and nobody else learns the event's name


# --- Where each one stands ----------------------------------------------------------------------------


def test_people_and_sign_up(run, organiser, make_person, client):
    event = run("session")
    assert stops(event, organiser)["People"].says == "Nobody has a place yet. Sign-up is open."
    register(event=event, person=make_person())
    shown = stops(event, organiser)["People"]
    assert shown.says == "1 person has a place. Sign-up is open." and shown.signup == "open"

    client.force_login(organiser)
    client.post(reverse("event_toggle_registration", args=[event.slug]), {"open": "0"})
    event.refresh_from_db()
    shown = stops(event, organiser)["People"]
    assert shown.signup == "closed" and "Sign-up is open" not in shown.says
    event.blocks = ["excel", "names"]  # only an Excel sheet brings people in
    assert not stops(event, organiser)["People"].signup


def test_judging_says_what_comes_next(run, organiser, admin_user, make_person):
    event, now = run("ideathon", switches={"add_judges": True, "manage_fields": True}), timezone.now()
    page = lambda name, *args: reverse(name, args=[event.slug, *args])  # noqa: E731
    judging = lambda person=organiser: stops(event, person)["Judges and marks"]  # noqa: E731

    def stands():
        shown = judging()
        return shown.says, shown.button, shown.url

    assert stands() == ("No judges yet.", "Add a judge", page("event_people"))
    judge = give_job(event, make_person(), Job.JUDGE)[0]
    assert stands()[1:] == ("Add a round", page("hackathon_manage_round_add"))
    round_ = Round.objects.create(event=event, name="Final")
    assert stands() == ("Final has no mark sheet yet.", "Make the mark sheet", page("hackathon_manage_round_edit", round_.pk))
    Criterion.objects.create(round=round_, label="Idea", max_marks=10)
    teams = [Team.objects.create(event=event, name=name) for name in ("Rocket", "Comet")]
    allocate_teams(round_, [judge], teams[:1])
    assert stands() == ("Final: 1 of 2 teams have a judge.", "Give them judges", page("hackathon_manage_allocations"))
    allocate_teams(round_, [judge], teams)
    assert stands()[:2] == ("Final has no time yet.", "Choose the time")
    round_.opens_at, round_.closes_at = now + timedelta(hours=1), now + timedelta(hours=3)
    round_.save()
    assert stands() == (f"Final opens {moment(round_.opens_at)}.", "See the rounds", page("hackathon_manage_rounds"))  # a student doesn't see marks
    round_.opens_at = now - timedelta(hours=1)
    round_.save()
    shown = judging(admin_user)
    assert (shown.says, shown.button) == ("Final is open. 0 of 2 mark sheets are in.", "See the rounds")  # there are no marks to see yet
    save_ratings(round_.assignments.first(), {round_.criteria.get(): 4}, "", submit=False)
    shown = judging(admin_user)
    assert (shown.button, shown.url) == ("See the marks", page("hackathon_marks"))


def test_between_two_rounds_an_admin_chooses_who_goes_on(run, organiser, admin_user, make_person):
    event, now = run("ideathon"), timezone.now()
    judge = give_job(event, make_person(), Job.JUDGE)[0]
    first, final = [Round.objects.create(event=event, name=name, position=n) for n, name in enumerate(("First look", "Final"), start=1)]
    lines = [Criterion.objects.create(round=round_, label="Idea", max_marks=10) for round_ in (first, final)]
    teams = [Team.objects.create(event=event, name=name) for name in ("Rocket", "Comet")]
    for round_ in (first, final):
        allocate_teams(round_, [judge], teams)
    judging = lambda person: stops(event, person)["Judges and marks"]  # noqa: E731

    def closes(at):
        first.opens_at, first.closes_at = now - timedelta(hours=2), at
        first.save()

    closes(now - timedelta(hours=1))
    assert judging(admin_user).says == "Final has no time yet."  # without marks there is nothing to choose by
    closes(now + timedelta(hours=1))
    save_ratings(first.assignments.first(), {lines[0]: 4}, "", submit=True)
    assert judging(admin_user).says == "First look is open. 1 of 2 mark sheets are in."
    closes(now - timedelta(hours=1))
    shown = judging(admin_user)
    assert (shown.says, shown.button) == ("First look is over. Which teams go on to Final?", "Choose who goes on")
    Event.objects.filter(pk=event.pk).update(starts_at=now - timedelta(hours=5), ends_at=now + timedelta(hours=5))
    event.refresh_from_db()  # on the day itself too, that is what an admin does next, and the others tick names
    assert judging(admin_user).now and not judging(organiser).now and stops(event, organiser)["Who came"].now
    assert shown.url == reverse("hackathon_advance", args=[event.slug, first.pk])
    assert judging(organiser).says.endswith("Ask an admin to do this.") and judging(organiser).button == "See the rounds"
    decide(first, teams, teams[:1], by=admin_user)
    final.opens_at = now - timedelta(minutes=1)
    final.save()
    assert judging(admin_user).says == "Final is open. 0 of 1 mark sheets are in."  # only the team that goes on counts


def test_someone_who_may_not_do_the_next_thing_is_shown_the_page_of_it(run, make_person):
    person = make_person()
    event = run("pitching", by=person, switches={"edit_rounds": False, "edit_allocations": False})  # adding judges is off at first
    judging = lambda: stops(event, person)["Judges and marks"]  # noqa: E731
    assert judging().says == "No judges yet. Ask an admin to do this."
    assert (judging().button, judging().url) == ("See the judges", f"{reverse('event_people', args=[event.slug])}#judges")
    give_job(event, make_person(), Job.JUDGE)
    assert judging().button == "See the rounds"
    # Who may add a round but not make its mark sheet is told the same.
    change_job(event.jobs.organisers().get(), switches={"edit_rounds": True})
    Round.objects.create(event=event, name="Final")
    assert (judging().says, judging().button) == ("Final has no mark sheet yet. Ask an admin to do this.", "See the rounds")


def test_one_stop_is_marked_as_the_next_one(run, organiser, make_event):
    next_up = lambda event: [stop.title for stop in stops_of(event, Rights(organiser, event)) if stop.now]  # noqa: E731
    now = timezone.now()
    assert next_up(run("session")) == []
    ideathon = run("ideathon")
    assert next_up(ideathon) == ["Problems"]
    ideathon.problems.create(title="Food waste")
    assert next_up(ideathon) == ["Judges and marks"]
    assert next_up(run("hackathon")) == ["Rooms"]
    on = {"starts_at": now - timedelta(hours=1), "ends_at": now + timedelta(hours=1)}
    assert next_up(run("ideathon", **on)) == ["Who came"]  # while it is on, the people come first
    over = {"starts_at": now - timedelta(days=2), "ends_at": now - timedelta(days=1)}
    assert next_up(run("session", **over)) == ["Report"] and next_up(run("pitching", **over)) == ["Winners"]
    assert next_up(run("normal", **over)) == ["Report"]  # it may well have no winners
    assert next_up(run("ideathon", status=Status.DRAFT)) == []  # first it has to go on the website


def test_who_came(run, organiser, make_person):
    event = run("session")
    registration, _ = register(event=event, person=make_person())
    assert stops(event, organiser)["Who came"].says == "Nobody is ticked yet."
    tick_here(registration, by=organiser)
    shown = stops(event, organiser)["Who came"]
    assert (shown.says, shown.button, shown.url) == ("1 of 1 are here.", "Tick names", reverse("who_came", args=[event.slug]))
    assert shown.links == [("List to print", reverse("who_came_print", args=[event.slug]))]  # one list is all that a session needs
    add_list(event, "After the break", timezone.now(), by=organiser)
    shown = stops(event, organiser)["Who came"]
    assert shown.says == "After the break: nobody is ticked yet." and shown.links[-1] == ("Lists", reverse("name_lists", args=[event.slug]))
    Event.objects.filter(pk=event.pk).update(starts_at=timezone.now() - timedelta(days=2), ends_at=timezone.now() - timedelta(days=1))
    event.refresh_from_db()
    assert stops(event, organiser)["Who came"].says == "1 of 1 were here."


def test_who_came_says_which_pages_an_event_has(run, organiser, admin_user):
    """The scanner where people have a pass, more lists where there are rounds or days, and attendance room by room."""
    passes, hack = run("normal"), run("hackathon")
    shown = stops(passes, organiser)["Who came"]
    assert shown.url == reverse("door", args=[passes.slug]) and ("Counts", reverse("door_counts", args=[passes.slug])) in shown.links
    ideathon = run("ideathon")
    links = lambda event: [words for words, _ in stops(event, organiser)["Who came"].links]  # noqa: E731
    assert "Lists" not in links(ideathon)
    for n in (1, 2):
        Round.objects.create(event=ideathon, name=f"Round {n}", position=n)
    assert "Lists" in links(ideathon)
    assert "Lists" in links(run("session", ends_at=timezone.now() + timedelta(days=5)))
    room = stops(hack, organiser)["Who came"]
    assert not room.links and room.says == "Attendance is taken room by room. 0 of 0 were here."
    assert room.url == reverse("hackathon_floors", args=[hack.slug])
    assert stops(hack, admin_user)["Who came"].url == reverse("classroom_lists", args=[hack.slug])


def test_what_is_not_theirs_is_not_offered(run, client, make_person):
    """An organiser with everything switched off sees where the event stands, and can change nothing."""
    person = make_person()
    event = run("hackathon", by=person)
    change_job(event.jobs.get(), switches=dict.fromkeys(event.jobs.get().parts, False))
    client.force_login(person)
    shown, page = stops(event, person), home_of(client, event)
    assert not {"Questions at sign-up", "Winners", "Report"} & set(shown)
    for name in ("event_what", "event_when", "event_who", "event_blocks", "event_cancel", "event_people_add", "hackathon_import_start", "hackathon_marks"):
        assert f'href="{reverse(name, args=[event.slug])}' not in page, name
    assert "Excel files" not in page and "Close sign-up" in page  # the switch for sign-up is every organiser's


def test_excel_files_follow_the_event_and_the_person(run, client, organiser, make_person):
    faculty = make_person(kind="faculty", employee_id="FAC77")
    session, ideathon = run("session"), run("ideathon")
    give_job(ideathon, faculty, Job.ORGANISER)
    client.force_login(organiser)
    links = [client.get(url).status_code for _, url in client.get(reverse("event_home", args=[session.slug])).context["files"]]
    assert links == [200, 200, 200]
    names = lambda event: [words for words, _ in client.get(reverse("event_home", args=[event.slug])).context["files"]]  # noqa: E731
    assert names(session) == ["Registrations", "Attendance", "Attendance hand-off"]
    assert "Teams" in names(ideathon) and "Marks by round" not in names(ideathon)
    client.force_login(faculty)
    assert "Marks by round" in names(ideathon)


# --- A draft, a cancelled event, one that is over -----------------------------------------------------


def test_a_draft_says_what_puts_it_on_the_website(run, client, organiser, admin_user):
    event = run("ideathon", status=Status.DRAFT)
    client.force_login(organiser)
    assert "Look once more, then ask" in home_of(client, event) and "Delete this draft" in home_of(client, event)
    Event.objects.filter(pk=event.pk).update(asked_at=timezone.now(), asked_by=organiser)
    assert "An admin looks at it now" in home_of(client, event)
    client.force_login(admin_user)
    page = home_of(client, event)
    assert "It waits for your yes" in page and "Yes or no?" in page and "Organiser One asked on" in page


def test_a_cancelled_event_keeps_only_what_is_left_to_look_at(run, client, organiser, admin_user):
    event = run("ideathon", status=Status.CANCELLED)
    assert list(stops(event, organiser)) == ["The event's page", "Who does what", "People", "Teams"]
    assert not stops(event, organiser)["People"].signup
    client.force_login(organiser)
    assert "Bring it back" not in home_of(client, event)  # an ideathon needs an admin's yes, also to come back
    client.force_login(admin_user)
    assert "Bring it back" in home_of(client, event)


# --- The list of events, and My events ----------------------------------------------------------------


def test_run_events_lists_what_waits_then_what_comes_then_what_was(run, client, organiser, admin_user, make_event):
    now = timezone.now()
    asked = run("pitching", status=Status.DRAFT, asked_at=now, asked_by=organiser)
    later, soon = run("session", starts_at=now + timedelta(days=9), ends_at=now + timedelta(days=9, hours=2)), run("ideathon")
    was, cancelled = run("session", starts_at=now - timedelta(days=9), ends_at=now - timedelta(days=8)), run("session", status=Status.CANCELLED)
    other = make_event(title="Someone else's")
    listed = lambda: {title: list(events) for title, events in client.get(reverse("manage")).context["groups"] if events}  # noqa: E731

    client.force_login(organiser)
    assert listed() == {"Now and next": [asked, soon, later], "Past and cancelled": [cancelled, was]}
    client.force_login(admin_user)
    groups = listed()
    assert groups["Waiting for your yes"] == [asked] and set(groups["Now and next"]) == {soon, later, other}
    page = client.get(reverse("manage")).content.decode()
    assert reverse("event_check", args=[asked.slug]) in page and reverse("event_home", args=[soon.slug]) in page


def test_the_list_of_past_events_is_short_until_someone_asks_for_all(run, client, organiser):
    now = timezone.now()
    for day in range(12):
        run("session", starts_at=now - timedelta(days=20 + day), ends_at=now - timedelta(days=19 + day))
    client.force_login(organiser)
    shown = lambda **asked: len(dict(client.get(reverse("manage"), asked).context["groups"])["Past and cancelled"])  # noqa: E731
    assert (shown(), shown(past="all")) == (10, 12)


def test_an_admin_has_a_card_for_each_event_that_waits(run, client, organiser, admin_user):
    asked = run("ideathon", status=Status.DRAFT, asked_at=timezone.now(), asked_by=organiser)
    card = cards_for(admin_user)[0]
    assert (card.title, card.url, card.now) == ("Say yes or no", reverse("event_check", args=[asked.slug]), True) and "Organiser One asked" in card.note
    assert [card.title for card in cards_for(admin_user)] == ["Say yes or no"]  # and not a second card to run it
    mine = cards_for(organiser)[0]
    assert mine.title == "Run the event" and mine.note.startswith("Waiting for an admin") and not mine.now
    Event.objects.filter(pk=asked.pk).update(asked_at=None, sent_back_note="Add the place")
    mine = cards_for(organiser)[0]
    assert mine.note.startswith("An admin wants something changed first") and mine.now


def test_the_menu_with_twelve_pages_is_only_at_hackathons(run, client, organiser):
    hack, ideathon = run("hackathon"), run("ideathon")
    client.force_login(organiser)
    teams = lambda event: client.get(reverse("event_teams", args=[event.slug]), follow=True).content.decode()  # noqa: E731
    menu = 'aria-label="Hackathon sections"'
    assert menu in teams(hack) and menu not in teams(ideathon)
    for event in (hack, ideathon):
        assert f'class="back-link" href="{reverse("event_home", args=[event.slug])}"' in teams(event)


def test_rooms_only_where_there_are_rooms(run, client, organiser):
    hack, session = run("hackathon"), run("session")
    client.force_login(organiser)
    for name in ("event_rooms", "hackathon_floors", "event_teams", "hackathon_marks"):
        assert client.get(reverse(name, args=[session.slug])).status_code == 404, name
    Room.objects.create(event=hack, name="L501")
    assert "L501" in client.get(reverse("hackathon_manage_rooms", args=[hack.slug])).content.decode()
