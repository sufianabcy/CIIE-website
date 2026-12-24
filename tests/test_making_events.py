"""Making an event in four short pages, changing it, and putting it on the website: the pages and the services behind them."""

from datetime import datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from access.models import EventJob, EventStarter
from access.selectors import Work
from access.services import give_job, let_start_events
from events import services
from events.forms import WhatForm, WhenForm, WhoForm
from events.models import Event, EventKind
from mailer.models import OutboxEmail
from registrations.services import register
from teams.forms import TeamSizeForm
from teams.models import Team
from teams.selectors import rules_of

pytestmark = pytest.mark.django_db
Stage, Status = Event.Stage, Event.Status


@pytest.fixture
def starter(make_person):
    """Someone who may start events, and is no admin."""
    person = make_person(full_name="Asha Rao", email="asha@example.com")
    let_start_events(person)
    return person


@pytest.fixture
def draft(starter):
    """A draft that someone started: draft("ideathon")."""

    def make(kind="session", **details):
        starts = timezone.now().replace(second=0, microsecond=0) + timedelta(days=10)
        return services.make_event(starter, **{"title": "Idea Sprint", "kind": EventKind.objects.get(slug=kind), "starts_at": starts,
                                               "ends_at": starts + timedelta(hours=2), **details})

    return make


def to(client, name, event, *args):
    return client.get(reverse(name, args=[event.slug, *args])).content.decode()


def subjects():
    return list(OutboxEmail.objects.order_by("pk").values_list("to_email", "subject"))


def at(moment) -> str:
    """As the box for a day and a time sends it."""
    return timezone.localtime(moment).strftime("%Y-%m-%dT%H:%M")


# --- Who may start one ------------------------------------------------------------------------------


def test_admins_and_the_people_on_the_list_start_events(client, admin_user, starter, make_person, make_event):
    organiser = make_person()
    give_job(make_event(), organiser, EventJob.Job.ORGANISER)
    for person, may in ((admin_user, True), (starter, True), (organiser, False), (make_person(), False)):
        client.force_login(person)
        assert Work(person).starts_events == may
        assert client.get(reverse("event_new")).status_code == client.get(reverse("event_new_when")).status_code == (200 if may else 403)
        assert (f'href="{reverse("event_new")}"' in client.get(reverse("my_events")).content.decode()) == may
    client.logout()
    assert reverse("signin") in client.get(reverse("event_new"))["Location"]


def test_an_admin_puts_someone_on_the_list_and_takes_them_off(client, admin_user, starter, make_person):
    student, page = make_person(full_name="Ravi Kumar", student_id="2300012345"), reverse("event_starters")
    client.force_login(starter)
    assert client.get(page).status_code == 403
    client.force_login(admin_user)
    found = client.get(page, {"q": "2300012345"}).content.decode()
    assert "Ravi Kumar" in found and "Let them start events" in found and "Asha Rao" in found
    client.post(page, {"person": student.pk, "do": "add"})
    row = EventStarter.objects.get(person=student)
    assert row.given_by == admin_user
    client.post(page, {"person": student.pk, "do": "add"})  # again changes nothing
    client.post(page, {"person": starter.pk, "do": "remove"})
    assert list(EventStarter.objects.all()) == [row]


# --- The four pages ---------------------------------------------------------------------------------


def test_four_short_pages_make_an_event(client, starter):
    client.force_login(starter)
    first = client.get(reverse("event_new"))
    assert "Step 1 of 4" in first.content.decode()
    offered = [str(kind.slug) for kind in first.context["form"].fields["kind"].queryset]
    assert offered == ["session", "ideathon", "pitching", "hackathon"]

    what = {"title": "Git from Zero", "kind": "session", "summary": "Bring a laptop.", "key": first.context["key"]}
    second = client.get(reverse("event_new_when"), what)
    assert "Step 2 of 4" in second.content.decode() and not Event.objects.exists()  # nothing is saved before there is a day

    address = second.wsgi_request.get_full_path()
    response = client.post(address, {"starts_at": "2030-01-09T16:00", "ends_at": "2030-01-09T18:00", "venue": "L501"})
    event = Event.objects.get()
    assert response["Location"] == reverse("event_who", args=[event.slug])
    assert (event.title, event.slug, event.kind_id, event.stage, event.summary) == ("Git from Zero", "git-from-zero", "session", Stage.DRAFT, "Bring a laptop.")
    assert event.blocks == event.kind.blocks and event.kl_only and event.venue == "L501"
    assert event.starts_at == timezone.make_aware(datetime(2030, 1, 9, 16, 0))
    job = event.jobs.get()
    assert (job.person, job.job) == (starter, "organiser") and job.allows("import") and job.allows("edit_event")

    assert "Step 3 of 4" in to(client, "event_who", event)
    response = client.post(reverse("event_who", args=[event.slug]), {"registration_enabled": "yes", "registration_closes_at": "2030-01-08T20:00"})
    assert response["Location"] == reverse("event_check", args=[event.slug])
    last = to(client, "event_check", event)
    assert "Step 4 of 4" in last and "Wed 9 Jan 2030, 4:00 PM to 6:00 PM" in last and "Sign-up closes: Tue 8 Jan 2030, 8:00 PM" in last
    assert "KL students can sign up on the website" in last and "Publish it" in last

    client.post(reverse("event_publish", args=[event.slug]))
    event.refresh_from_db()
    assert event.stage == Stage.OPEN
    client.logout()
    assert "Git from Zero" in client.get(reverse("event_list")).content.decode()


def test_the_back_button_leads_to_the_same_draft_and_not_to_a_second_one(client, starter):
    client.force_login(starter)
    address = reverse("event_new_when") + "?title=Twice&kind=session&key=abc12345"
    when = {"starts_at": "2030-01-09T16:00", "ends_at": "2030-01-09T18:00"}
    client.post(address, when)
    event = Event.objects.get()
    for response in (client.get(address), client.post(address, when)):
        assert response["Location"] == reverse("event_when", args=[event.slug])
    assert Event.objects.count() == 1
    client.post(address.replace("abc12345", "other678"), when)  # the pages from the start again make another one
    assert list(Event.objects.order_by("pk").values_list("slug", flat=True)) == ["twice", "twice-2"]


def test_page_two_goes_back_to_page_one_when_something_is_missing_there(client, starter):
    client.force_login(starter)
    page = client.get(reverse("event_new_when"), {"title": "", "kind": "cake"}).content.decode()
    assert "Step 1 of 4" in page and "This field is required." in page
    # A kind that is no longer offered can't be picked either.
    assert not WhatForm({"title": "Old way", "kind": "normal"}).is_valid()


def test_an_admin_needs_no_job_at_the_event_they_make(client, admin_user):
    client.force_login(admin_user)
    assert 'value="hackathon"' in client.get(reverse("event_new"), {"kind": "hackathon"}).content.decode().split("checked")[0][-400:]
    client.post(reverse("event_new_when") + "?title=Big Hack&kind=hackathon", {"starts_at": "2030-02-01T09:00", "ends_at": "2030-02-02T09:00"})
    event = Event.objects.get()
    assert not event.jobs.exists() and event.has("rooms")
    client.post(reverse("event_publish", args=[event.slug]))  # without asking anyone
    event.refresh_from_db()
    assert event.stage == Stage.OPEN


def test_short_links_are_free_and_can_be_an_address(make_event):
    make_event(slug="git"), make_event(slug="git-2")
    assert services.new_slug("Git!") == "git-3"
    assert services.new_slug("Faculty requests") == "faculty-requests-2"  # /manage/faculty-requests/ is another page
    assert services.new_slug("డిజైన్") == "event"
    assert len(services.new_slug("A very long name for an event that never ends " * 3)) <= 40


# --- What each page asks ----------------------------------------------------------------------------


def test_the_event_ends_after_it_starts():
    form = WhenForm({"starts_at": "2030-01-09T16:00", "ends_at": "2030-01-09T16:00"})
    assert form.errors == {"ends_at": ["The event must end after it starts."]}


def test_the_end_fills_in_only_for_a_kind_that_always_takes_the_same_time(client, starter):
    client.force_login(starter)
    pages = {kind: client.get(reverse("event_new_when"), {"title": "Something", "kind": kind}).content.decode() for kind in ("session", "ideathon")}
    assert 'data-hours="2"' in pages["session"] and "data-hours" not in pages["ideathon"]


def test_sign_up_and_team_sizes_make_sense(draft):
    event = draft("ideathon")
    right = {"registration_enabled": "yes", "registration_opens_at": "", "registration_closes_at": ""}
    form = WhoForm(right, instance=event)
    assert form.is_valid() and form.cleaned_data["registration_enabled"] is True
    for wrong, box in (({"registration_opens_at": at(event.ends_at)}, "registration_opens_at"),
                       ({"registration_opens_at": "2026-12-02T10:00", "registration_closes_at": "2026-12-01T10:00"}, "registration_closes_at"),
                       ({"registration_enabled": ""}, "registration_enabled")):
        assert set(WhoForm({**right, **wrong}, instance=event).errors) == {box}, wrong
    assert TeamSizeForm({"smallest": 2, "largest": 5}).is_valid() and TeamSizeForm({"smallest": 3, "largest": 3}).is_valid()
    for smallest, largest, box in ((6, 5, "largest"), (2, 99, "largest"), (0, 5, "smallest"), ("", 5, "smallest")):
        assert set(TeamSizeForm({"smallest": smallest, "largest": largest}).errors) == {box}
    assert set(WhoForm(instance=draft("session")).fields) == {"registration_enabled", "registration_opens_at", "registration_closes_at"}
    event.blocks = ["excel"]
    assert not WhoForm(instance=event).fields


def test_who_can_come_asks_how_big_a_team_is_where_people_come_in_teams(client, starter, draft):
    event = draft("ideathon")
    client.force_login(starter)
    page = reverse("event_who", args=[event.slug])
    assert "Smallest team" in to(client, "event_who", event) and "Smallest team" not in to(client, "event_who", draft("session"))
    wrong = client.post(page, {"registration_enabled": "no", "smallest": 4, "largest": 2}).content.decode()
    assert "The largest team can&#x27;t be smaller than the smallest." in wrong
    event.refresh_from_db()
    assert event.registration_enabled and rules_of(event).size == "1 to 6"  # nothing is saved while something is wrong
    client.post(page, {"registration_enabled": "no", "smallest": 2, "largest": 4})
    event.refresh_from_db()
    assert not event.registration_enabled and rules_of(event).size == "2 to 4"
    assert "In teams of 2 to 4" in to(client, "event_check", event)


def test_another_kind_brings_its_own_blocks_while_the_event_is_a_draft(client, starter, draft):
    event = draft("session")
    client.force_login(starter)
    page = reverse("event_what", args=[event.slug])
    response = client.post(page, {"title": "Idea Day", "kind": "ideathon", "summary": "", "description": "Bring ideas.", "slug": "idea-day"})
    assert response["Location"] == reverse("event_check", args=["idea-day"])
    event.refresh_from_db()
    assert event.has("judges") and not event.kl_only and event.description == "Bring ideas."

    services.publish(event, starter_admin(event))
    page = reverse("event_what", args=["idea-day"])
    assert set(client.get(page).context["form"].fields) == {"title", "summary", "description"}
    response = client.post(page, {"title": "Idea Day 2030", "kind": "session", "slug": "other"})
    event.refresh_from_db()
    assert response["Location"] == reverse("event_home", args=["idea-day"])
    assert (event.title, event.kind_id, event.slug) == ("Idea Day 2030", "ideathon", "idea-day")


def starter_admin(event):
    """An admin who says yes to the event."""
    from people.models import Person

    return Person.objects.create_user(email="yes@example.com", full_name="Yes Admin", is_staff=True, is_superuser=True)


def test_a_short_link_that_another_event_has_is_refused_and_the_page_still_works(client, starter, draft, make_event):
    make_event(slug="taken")
    event = draft()
    client.force_login(starter)
    page = client.post(reverse("event_what", args=[event.slug]), {"title": "Git", "kind": "session", "slug": "taken"}).content.decode()
    assert "already exists" in page and f'action="{reverse("event_what", args=["taken"])}"' not in page
    event.refresh_from_db()
    assert event.slug == "idea-sprint"


def test_only_its_organisers_change_an_event(client, draft, make_person):
    event, stranger, helper = draft(), make_person(), make_person()
    give_job(event, helper, EventJob.Job.ORGANISER, switches={"edit_event": False})
    for person in (stranger, helper):
        client.force_login(person)
        for name in ("event_what", "event_when", "event_who", "event_check", "event_cancel", "event_report_details"):
            assert client.get(reverse(name, args=[event.slug])).status_code == 403, name
        for name in ("event_publish", "event_ask", "event_hide", "event_delete", "event_send_back"):
            assert client.post(reverse(name, args=[event.slug])).status_code == 403, name


# --- A big event waits for a yes ---------------------------------------------------------------------


def test_a_big_event_waits_until_an_admin_says_yes(client, starter, draft, admin_user, django_capture_on_commit_callbacks):
    event = draft("ideathon")
    client.force_login(starter)
    assert "Ask for a yes" in to(client, "event_check", event)
    client.post(reverse("event_publish", args=[event.slug]))  # not by themselves
    event.refresh_from_db()
    assert event.stage == Stage.DRAFT

    client.post(reverse("event_ask", args=[event.slug]))
    client.post(reverse("event_ask", args=[event.slug]))  # twice is one question
    event.refresh_from_db()
    assert event.stage == Stage.WAITING and event.asked_by == starter
    assert subjects() == [(admin_user.email, "[KL-CIIE] Yes or no? Idea Sprint")]
    assert reverse("event_check", args=[event.slug]) in OutboxEmail.objects.get().text_body
    assert "Waiting for a yes" in to(client, "event_check", event)
    client.logout()
    assert client.get(event.get_absolute_url()).status_code == 404

    client.force_login(admin_user)
    assert "Asha Rao wants to put this event on the website" in to(client, "event_check", event)
    client.post(reverse("event_publish", args=[event.slug]))
    event.refresh_from_db()
    assert event.stage == Stage.OPEN and event.asked_at is None
    assert subjects()[1:] == [(starter.email, "[KL-CIIE] Yes! Idea Sprint is on the website")]


def test_an_admin_sends_it_back_with_a_note(client, starter, draft, admin_user):
    event = draft("pitching")
    services.ask(event, starter)
    client.force_login(admin_user)
    back = reverse("event_send_back", args=[event.slug])
    client.post(back, {"note": "  "})
    event.refresh_from_db()
    assert event.stage == Stage.WAITING  # it needs a note
    assert client.post(back, {"note": "Please add\nthe place."})["Location"] == reverse("manage")
    event.refresh_from_db()
    assert event.stage == Stage.DRAFT and event.sent_back_note == "Please add the place."
    assert subjects()[1:] == [(starter.email, "[KL-CIIE] Please change something first: Idea Sprint")]

    client.force_login(starter)
    assert "Please add the place." in to(client, "event_home", event) and "Please add the place." in to(client, "event_check", event)
    services.ask(event, starter)
    event.refresh_from_db()
    assert event.stage == Stage.WAITING and not event.sent_back_note
    services.publish(event, admin_user)
    with pytest.raises(services.NotAllowed):
        services.send_back(event, admin_user, "Too late")


# --- Off the website again ---------------------------------------------------------------------------


def test_an_event_goes_off_the_website_only_while_nobody_has_a_place(client, starter, draft, make_person):
    event = draft()
    services.publish(event, starter)
    client.force_login(starter)
    client.post(reverse("event_hide", args=[event.slug]))
    event.refresh_from_db()
    assert event.stage == Stage.DRAFT
    services.publish(event, starter)
    event.refresh_from_db()
    register(event=event, person=make_person(), source="import")
    page = client.post(reverse("event_hide", args=[event.slug]), follow=True).content.decode()
    event.refresh_from_db()
    assert "Cancel the event instead" in page and event.status == Status.PUBLISHED


def test_cancelling_tells_everyone_who_has_a_place(client, starter, draft, make_person):
    event = draft()
    with pytest.raises(services.NotAllowed):
        services.cancel(event)  # a draft is deleted instead
    services.publish(event, starter)
    event.refresh_from_db()
    student, gone = make_person(email="here@example.com"), make_person(email="gone@example.com")
    register(event=event, person=student, source="import")
    from registrations.services import cancel

    cancel(register(event=event, person=gone, source="import")[0], by=gone)
    client.force_login(starter)
    assert "Email the one person who has a place" in to(client, "event_cancel", event)
    client.post(reverse("event_cancel", args=[event.slug]), {"email": "on", "note": "The hall is closed."})
    event.refresh_from_db()
    assert event.stage == Stage.CANCELLED
    assert subjects() == [("here@example.com", "[KL-CIIE] Cancelled: Idea Sprint")] and "The hall is closed." in OutboxEmail.objects.get().text_body

    client.force_login(student)
    mine = client.get(reverse("my_events"))
    assert mine.context["next_up"] is None and "Event cancelled" in mine.content.decode()
    assert "This event was cancelled." in client.get(event.get_absolute_url()).content.decode()

    client.force_login(starter)
    client.post(reverse("event_publish", args=[event.slug]))  # back again
    client.force_login(student)
    assert client.get(reverse("my_events")).context["next_up"].event == event


def test_a_cancelled_big_event_comes_back_only_with_an_admins_yes(starter, draft, admin_user):
    event = draft("ideathon")
    services.publish(event, admin_user)
    event.refresh_from_db()
    services.cancel(event)
    with pytest.raises(services.NotAllowed):
        services.publish(event, starter)
    assert services.publish(event, admin_user).status == Status.PUBLISHED


def test_a_draft_is_deleted_only_while_it_is_empty(client, starter, draft, make_person):
    client.force_login(starter)
    empty, with_people, published = draft(), draft("ideathon"), draft()
    register(event=with_people, person=make_person(), source="import")
    services.publish(published, starter)
    assert client.post(reverse("event_delete", args=[empty.slug]))["Location"] == reverse("manage")
    for event in (with_people, published):
        assert client.post(reverse("event_delete", args=[event.slug]))["Location"] == reverse("event_home", args=[event.slug])
    assert set(Event.objects.all()) == {with_people, published}


def test_whoever_was_added_to_a_draft_doesnt_hear_of_it(client, starter, draft, make_person):
    """An organiser fills the event before it is on the website, and before an admin said yes to it."""
    from registrations.notify import notify_added

    event, student = draft("ideathon"), make_person()
    registration, _ = register(event=event, person=student, source="import")
    assert not notify_added(registration) and not OutboxEmail.objects.exists()
    client.force_login(student)
    assert "Idea Sprint" not in client.get(reverse("my_events")).content.decode()
    assert client.get(reverse("my_hackathon", args=[event.slug])).status_code == 404


# --- What an event has, and the kinds ----------------------------------------------------------------


def test_an_admin_switches_single_things_on_and_off(client, starter, draft, admin_user):
    event = draft("ideathon")
    page = reverse("event_blocks", args=[event.slug])
    client.force_login(starter)
    assert client.get(page).status_code == 403
    client.force_login(admin_user)
    form = client.get(page).context["form"]
    assert {name for name in event.blocks if form[name].value()} == set(event.blocks)

    on = dict.fromkeys(event.blocks, "on")
    del on["teams"]
    refused = client.post(page, {**on, "kind": "ideathon"}).content.decode()
    assert "“Judges give marks” needs “People come in teams”." in refused
    Team.objects.create(event=event, name="Rocket")
    client.post(page, {"kind": "ideathon", "signup": "on", "names": "on"})
    event.refresh_from_db()
    assert event.blocks == ["signup", "names"] and event.teams.count() == 1  # the team is only hidden
    refused = client.post(page, {"kind": "ideathon"}).content.decode()
    assert "Switch on at least one thing." in refused

    # Another kind sets all the switches, and nothing is saved before Save.
    form = client.get(page, {"kind": "hackathon"}).context["form"]
    assert form["rooms"].value() and form["kl_only"].value()
    event.refresh_from_db()
    assert event.kind_id == "ideathon"
    client.post(page, {"kind": "hackathon", "kl_only": "on", **dict.fromkeys(EventKind.objects.get(slug="hackathon").blocks, "on")})
    event.refresh_from_db()
    assert event.is_hackathon and event.has("rooms") and event.kl_only


def test_sign_up_follows_its_block(draft):
    event = draft("session")
    event = services.set_blocks(event, ["excel", "names"], kind=event.kind, kl_only=True)
    assert not event.registration_enabled
    with pytest.raises(services.NotAllowed):
        services.set_signup(event, True)
    event = services.set_blocks(event, ["signup", "names"], kind=event.kind, kl_only=True)
    assert event.registration_enabled
    services.set_signup(event, False)
    assert not services.set_blocks(event, ["signup", "excel"], kind=event.kind, kl_only=True).registration_enabled


def test_an_admin_adds_a_kind_of_event_without_a_programmer(client, starter, draft, admin_user):
    event = draft("session")
    client.force_login(starter)
    assert client.get(reverse("event_kinds")).status_code == client.get(reverse("event_kind_add")).status_code == 403
    client.force_login(admin_user)
    client.post(reverse("event_kind_add"),
                {"name": "Quiz night", "summary": "Teams answer questions.", "hours": "3", "teams": "on", "names": "on", "is_offered": "on"})
    kind = EventKind.objects.get(name="Quiz night")
    assert (kind.slug, kind.blocks, kind.is_offered, kind.hours) == ("quiz-night", ["teams", "names"], True, 3)
    assert "Quiz night" in client.get(reverse("event_new")).content.decode() and "Quiz night" in client.get(reverse("event_kinds")).content.decode()

    # A change counts for the events that come after it. The ones that are there keep what they have.
    session = EventKind.objects.get(slug="session")
    client.post(reverse("event_kind", args=["session"]), {"name": "Session", "summary": "", "signup": "on"})
    session.refresh_from_db()
    event.refresh_from_db()
    assert session.blocks == ["signup"] and not session.is_offered and event.has("names")
    assert "Session" not in str(client.get(reverse("event_new")).context["form"]["kind"])
    assert "Switch on at least one thing." in client.post(reverse("event_kind", args=["session"]), {"name": "Session"}).content.decode()


# --- Questions at sign-up ----------------------------------------------------------------------------


def test_questions_are_added_ordered_and_changed(client, starter, draft):
    event = draft("ideathon")
    client.force_login(starter)
    add, page = reverse("event_question_add", args=[event.slug]), reverse("event_questions", args=[event.slug])
    assert "List the choices" in client.post(add, {"label": "T-shirt size?", "kind": "choice", "options": ""}).content.decode()
    client.post(add, {"label": "T-shirt size?", "kind": "choice", "options": "S\n\n M \nL", "required": "on"})
    client.post(add, {"label": "Why do you come?", "kind": "long_text", "options": "left over"})
    client.post(add, {"label": "T-shirt size?", "kind": "short_text"})
    size, why, again = event.questions.all()
    assert (size.key, size.options, size.required, again.key) == ("t-shirt-size", ["S", "M", "L"], True, "t-shirt-size-2")
    assert why.options == [] and not why.required

    client.post(page, {"question": again.pk, "move": "up"})
    client.post(page, {"question": size.pk, "move": "up"})  # it is the first already
    assert list(event.questions.all()) == [size, again, why]
    client.post(reverse("event_question_delete", args=[event.slug, again.pk]))
    assert list(event.questions.all()) == [size, why]
    client.post(reverse("event_question", args=[event.slug, why.pk]), {"label": "What brings you here?", "kind": "long_text"})
    why.refresh_from_db()
    assert (why.label, why.key) == ("What brings you here?", "why-do-you-come")


def test_once_people_have_answered_a_question_is_hidden_instead_of_deleted(client, starter, draft, make_person):
    event = draft("ideathon")
    question = event.questions.create(key="size", label="Size?", kind="choice", options=["S", "M"])
    register(event=event, person=make_person(), source="import")
    client.force_login(starter)
    page = reverse("event_question", args=[event.slug, question.pk])
    assert "Delete this question" not in client.get(page).content.decode()
    client.post(reverse("event_question_delete", args=[event.slug, question.pk]))
    assert "existing choices cannot be removed" in client.post(page, {"label": "Size?", "kind": "choice", "options": "S"}).content.decode()
    assert "cannot become required" in client.post(page, {"label": "Size?", "kind": "choice", "options": "S\nM", "required": "on"}).content.decode()
    client.post(page, {"label": "Your size?", "kind": "choice", "options": "S\nM\nL", "is_hidden": "on"})
    question.refresh_from_db()
    assert (question.label, question.options, question.is_hidden) == ("Your size?", ["S", "M", "L"], True)


def test_the_page_for_questions_is_only_there_where_an_event_has_them(client, starter, draft):
    client.force_login(starter)
    assert client.get(reverse("event_questions", args=[draft("session").slug])).status_code == 404


# --- The report --------------------------------------------------------------------------------------


def test_the_report_asks_only_for_what_the_website_cant_know(client, starter, draft):
    event = draft(starts_at=timezone.make_aware(datetime(2030, 3, 4, 16, 0)), ends_at=timezone.make_aware(datetime(2030, 3, 4, 18, 0)), venue="L501")
    client.force_login(starter)
    page = reverse("event_report_details", args=[event.slug])
    form = client.get(page).context["form"]
    assert (form["academic_year"].value(), form["time_slot"].value()) == ("2029-30", "4:00 PM to 6:00 PM")
    assert "Student lead" in to(client, "event_report", event)
    response = client.post(page, {
        "unit": "KL-CIIE", "academic_year": "2029-30", "time_slot": "4:00 PM to 6:00 PM", "faculty_in_charge_name": "Dr. Rao",
        "faculty_in_charge_id": "1234", "student_lead_name": "Asha", "student_lead_id": "2300012345", "report_status": "ready",
    })
    assert response["Location"] == reverse("event_report", args=[event.slug])
    report = to(client, "event_report", event)
    assert "Nothing missing" in report and "Ready for sign-off" in report and "Dr. Rao" in report
