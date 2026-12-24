"""An event that is open for students: nobody signs up, anyone can just come, and the team types their ID numbers."""

import json
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from access.services import change_job, give_job
from attendance.models import Presence
from attendance.selectors import groups_on, how_many
from attendance.services import MOST_IDS, AttendanceError, add_ids, add_list, add_someone, list_to_tick, note, untick
from events import services
from events.forms import WhoForm
from events.models import Event
from events.selectors import report_numbers
from people.models import Person
from registrations.models import Registration
from registrations.services import RegistrationError, add_person, register
from tests.excel import xlsx
from tests.reading import words

pytestmark = pytest.mark.django_db
Entry, Source = Event.Entry, Registration.Source
ASHA, RAVI = "2300031011", "2300031012"


@pytest.fixture
def talk(make_event, organiser):
    """Open for students, and about to start."""
    now = timezone.now()
    event = make_event(kind="session", title="Learn Git", venue="L501", kl_only=True, starts_at=now + timedelta(minutes=5), ends_at=now + timedelta(hours=2))
    give_job(event, organiser, "organiser")
    return services.change(event, entry=Entry.WALK_IN)


@pytest.fixture
def volunteer(client, talk, make_person):
    person = make_person(full_name="Vikram Volunteer")
    give_job(talk, person, "volunteer")
    client.force_login(person)
    return person


def type_ids(client, event, ids, on=None, **extra):
    """Without JavaScript the box sends what was typed, and the page comes again with what became of it."""
    on = on or list_to_tick(event)
    return words(client.post(reverse("who_came_ids", args=[event.slug, on.pk]), {"ids": ids}, follow=True, **extra).content.decode())


def send(client, event, *ticks) -> dict:
    """What static/js/names.js sends, and what the page hears back."""
    on = list_to_tick(event)
    answer = client.post(reverse("tick_later", args=[event.slug, on.pk]), {"ticks": ",".join(ticks)}, HTTP_HX_REQUEST="true")
    assert answer.status_code == 204
    return json.loads(answer["HX-Trigger"])["ticks-sent"]


def on_the_list(event) -> list[str]:
    return [place.person.display_name for group in groups_on(list_to_tick(event)) for place in group.people]


# --- Making it --------------------------------------------------------------------------------------


def test_open_for_students_is_a_choice_on_the_page_who_can_come(client, organiser, make_event):
    event = make_event(kind="session", title="Learn Git", kl_only=True, status=Event.Status.DRAFT)
    give_job(event, organiser, "organiser")
    client.force_login(organiser)
    who = reverse("event_who", args=[event.slug])
    page = words(client.get(who).content.decode())
    assert "Open for students Any KL student can just come. Nobody signs up, and you type their ID numbers at the event." in page
    answer = client.post(who, {"entry": "walk_in", "registration_closes_at": "2001-01-01T10:00"})  # the times are hidden, and don't count
    assert answer["Location"] == reverse("event_check", args=[event.slug])
    event.refresh_from_db()
    assert event.is_walk_in and not event.registration_enabled
    last = words(client.get(reverse("event_check", args=[event.slug])).content.decode())
    assert "Who can come Open for students" in last and "Sign-up" not in last and "Put it on the website" in last
    client.post(reverse("event_publish", args=[event.slug]))  # and it is there, without an admin's yes
    client.logout()
    page = words(client.get(event.get_absolute_url()).content.decode())
    assert "Open for all KL students" in page and "You don&#x27;t have to sign up. Just come, and say your KL ID at the door." in page
    assert "Register for free" not in page
    assert "No sign-up, just come" in client.get(reverse("event_list")).content.decode()


def test_only_an_event_with_a_plain_list_of_names_can_be_open_for_students(make_event):
    ways = {kind: make_event(kind=kind).entries for kind in ("session", "ideathon", "pitching", "hackathon", "normal")}
    assert ways.pop("session") == [Entry.SIGN_UP, Entry.WALK_IN, Entry.ADDED]
    assert all(entries == [Entry.SIGN_UP, Entry.ADDED] for entries in ways.values())  # teams and passes come before the day
    without_sign_up = make_event(blocks=["names"])
    assert list(WhoForm(instance=without_sign_up).fields) == ["entry"]
    assert not WhoForm({"entry": "walk_in"}, instance=make_event(kind="ideathon")).is_valid()


def test_another_kind_takes_only_the_way_in_that_it_can_have(talk):
    kind = talk.kind
    assert services.set_blocks(talk, ["names", "report"], kind=kind, kl_only=True).is_walk_in
    talk = services.set_blocks(talk, ["names", "teams"], kind=kind, kl_only=True)
    assert talk.entry == Entry.ADDED and not talk.walk_in
    assert services.set_blocks(talk, ["signup", "names"], kind=kind, kl_only=True).entry == Entry.SIGN_UP


def test_the_switch_for_sign_up_leaves_an_open_event_alone(talk):
    assert services.set_signup(talk, False).is_walk_in
    assert services.set_signup(talk, True).entry == Entry.SIGN_UP
    assert services.set_signup(talk, False).entry == Entry.ADDED


def test_nobody_signs_up(client, talk, make_person):
    asha = make_person(full_name="Asha Rao", student_id=ASHA)
    with pytest.raises(RegistrationError, match="Just come"):
        register(event=talk, person=asha)
    client.force_login(asha)
    client.post(reverse("register", args=[talk.slug]), {})
    assert not talk.registrations.exists()


# --- On the day -------------------------------------------------------------------------------------


def test_the_box_is_there_before_anyone_came(client, talk, volunteer):
    page = client.get(reverse("who_came", args=[talk.slug])).content.decode()
    assert 'name="ids"' in page and 'inputmode="numeric"' in page and "Nobody has come yet." in page
    assert "isn&#x27;t here yet" not in page and "isn't here yet" not in page  # nobody is waited for


def test_a_number_is_enough_for_someone_the_website_doesnt_know(client, talk, volunteer):
    page = type_ids(client, talk, ASHA)
    assert f"{ASHA} is here." in page and "1 person came" in page and "Name not known yet" in page
    place = talk.registrations.get()
    person = place.person
    assert (person.student_id, person.email, person.full_name, person.institution) == (ASHA, f"{ASHA}@kluniversity.in", "", "KL University")
    assert not person.profile_complete and place.source == Source.WALK_IN and place.created_by == volunteer
    assert place.presences.get().how == Presence.How.WALK_IN and place.presences.get().by == volunteer


def test_people_are_found_by_any_number_they_have(client, talk, volunteer, make_person):
    make_person(full_name="Asha Rao", student_id=ASHA)
    make_person(full_name="Dr. Sita", employee_id="1234", kind=Person.Kind.FACULTY)
    before = Person.objects.count()
    assert "Asha Rao is here." in type_ids(client, talk, ASHA)
    assert "Dr. Sita is here." in type_ids(client, talk, "1234")
    assert "Asha Rao was here already." in type_ids(client, talk, ASHA)
    assert Person.objects.count() == before and on_the_list(talk) == ["Dr. Sita", "Asha Rao"]  # whoever came last is on top


def test_a_whole_column_of_numbers_at_once(client, talk, volunteer):
    page = type_ids(client, talk, f"{ASHA}\n{RAVI}, 23000;\t{ASHA}\nnobody@example.com")
    assert "2 more people are here." in page and "2 people came" in page
    assert "23000: Nobody has this ID yet, and a KL ID has 8 to 12 digits." in page
    assert "They were all here already." in type_ids(client, talk, f"{ASHA} {RAVI}")
    assert "nobody@example.com: They are new here, so type their name too." in page
    came, refused = add_ids(list_to_tick(talk), " ".join(str(2300040000 + n) for n in range(MOST_IDS + 1)), by=volunteer)
    assert not came and refused == [f"These are {MOST_IDS + 1} numbers. Type at most {MOST_IDS} at once."]


def test_typed_numbers_that_waited_on_a_phone_have_the_time_they_were_typed(client, talk, volunteer):
    heard = send(client, talk, f"#{ASHA}:1:600", f"#{RAVI}:1:0", "#23:1:0")
    assert heard["says"] == "2 more people are here." and [why.split(":")[0] for why in heard["refused"]] == ["23"]
    asha = Presence.objects.get(registration__person__student_id=ASHA)
    assert 590 < (timezone.now() - asha.at).total_seconds() < 700
    assert send(client, talk, f"#{ASHA}:1:5") == {"says": f"{ASHA} was here already.", "refused": []}
    assert send(client, talk, f"{asha.registration_id}:0:1") == {"says": "", "refused": []}  # an ordinary tick, taken away
    assert on_the_list(talk) == [RAVI]


def test_the_wrong_number_leaves_the_list_with_its_tick(client, talk, volunteer, organiser, make_person):
    type_ids(client, talk, f"{ASHA} {RAVI}")
    on, wrong = list_to_tick(talk), talk.registrations.get(person__student_id=RAVI)
    page = client.get(reverse("who_came", args=[talk.slug])).content.decode()
    assert f"Take {RAVI} off the list?" in page
    answer = client.post(reverse("tick_name", args=[talk.slug, on.pk, wrong.pk]), {"here": "0"}, HTTP_HX_REQUEST="true").content.decode()
    assert f'id="name-{wrong.pk}"' not in answer and "<strong>1</strong> person came" in answer
    assert on_the_list(talk) == [ASHA]
    type_ids(client, talk, RAVI)  # it was right after all
    wrong.refresh_from_db()
    assert wrong.is_confirmed and wrong.came and talk.registrations.count() == 2

    # Someone the organisers had put on the list before stays there without a tick.
    guest = add_person(talk, make_person(full_name="Expected Guest"), source=Source.IMPORT, by=organiser).registration
    note(on, guest, True, by=organiser)
    untick(on, guest, by=organiser)
    assert on_the_list(talk)[-1] == "Expected Guest" and how_many(on) == {"here": 2, "total": 3}


def test_someone_who_came_on_two_days_stays_until_both_ticks_are_gone(talk, organiser):
    services.change(talk, ends_at=talk.ends_at + timedelta(days=1))
    first, second = list_to_tick(talk), add_list(talk, "Tomorrow", timezone.now() + timedelta(days=1), by=organiser)
    [(presence, _)], _ = add_ids(first, ASHA, by=organiser)
    add_ids(second, ASHA, by=organiser)
    place = presence.registration
    untick(first, place, by=organiser)
    place.refresh_from_db()
    assert place.is_confirmed and place.came
    untick(second, place, by=organiser)
    place.refresh_from_db()
    assert not place.is_confirmed


def test_only_who_takes_attendance_there_types_numbers(client, talk, volunteer, make_person):
    change_job(talk.jobs.get(person=volunteer), switches={"take_attendance": False})
    address = reverse("who_came_ids", args=[talk.slug, list_to_tick(talk).pk])
    assert client.post(address, {"ids": ASHA}).status_code == 403 and client.get(address).status_code == 405
    client.force_login(make_person())
    assert client.post(address, {"ids": ASHA}).status_code == 403 and not talk.registrations.exists()


def test_elsewhere_someone_new_still_needs_a_name(make_event, organiser):
    session = make_event(kind="session")
    with pytest.raises(AttendanceError, match="type their name too"):
        add_someone(list_to_tick(session), kl_id=ASHA, by=organiser)


def test_the_printed_list_has_lines_to_write_on(client, talk, organiser):
    client.force_login(organiser)
    page = client.get(reverse("who_came_print", args=[talk.slug])).content.decode()
    assert page.count('class="empty-line"') == 25 and "write the ID number of whoever comes here" in page


# --- What the others see ----------------------------------------------------------------------------


def test_the_pages_of_the_team_speak_of_numbers(client, talk, volunteer, organiser):
    page = words(client.get(reverse("my_events")).content.decode())
    assert "Type ID numbers" in page and "are here" not in page
    client.force_login(organiser)
    home = reverse("event_home", args=[talk.slug])
    page = words(client.get(home).content.decode())
    assert "Nobody signs up. Whoever comes goes on the list." in page and "Nobody has come yet." in page and "Open sign-up" not in page
    assert "Open for students" in words(client.get(reverse("manage")).content.decode())
    add_ids(list_to_tick(talk), f"{ASHA} {RAVI}", by=organiser)
    page = words(client.get(home).content.decode())
    assert "Nobody signs up. 2 people are on the list." in page and "2 people came so far." in page
    assert "2 came" in words(client.get(reverse("manage")).content.decode())
    assert "2 came" in words(client.get(reverse("my_events")).content.decode())
    assert "Name not known yet" in client.get(reverse("participants", args=[talk.slug])).content.decode()


def test_the_report_counts_who_came(client, talk, organiser, make_person):
    make_person(full_name="Dr. Sita", employee_id="1234", kind=Person.Kind.FACULTY)
    add_ids(list_to_tick(talk), f"{ASHA} {RAVI} 1234", by=organiser)
    numbers = report_numbers(talk)
    assert (numbers["attended"], numbers["kl_attended"], numbers["registered_online"]) == (3, 2, 0)
    client.force_login(organiser)
    page = words(client.get(reverse("event_report", args=[talk.slug])).content.decode())
    assert "Nobody had to: it was open for students" in page and "registered online" not in page


def test_they_give_their_name_when_they_sign_in(client, talk, organiser, visitor):
    add_ids(list_to_tick(talk), ASHA, by=organiser)
    asha = visitor.come_in_with_a_code(f"{ASHA}@kluniversity.in", full_name="Asha Rao", role="student")
    assert asha == talk.registrations.get().person and asha.full_name == "Asha Rao"
    assert on_the_list(talk) == ["Asha Rao"]
    page = words(client.get(talk.get_absolute_url()).content.decode())
    assert "You were here" in page and "Cancel my place" not in page
    assert "Learn Git" in client.get(reverse("my_events")).content.decode()


def test_a_sheet_brings_the_names_that_are_missing(client, talk, organiser, admin_user):
    add_ids(list_to_tick(talk), f"{ASHA} {RAVI}", by=organiser)
    client.force_login(admin_user)
    sheet = xlsx([["Name", "KL ID"], ["Asha Rao", ASHA], ["Ravi Kumar", RAVI]])
    steps = client.post(reverse("hackathon_upload", args=[talk.slug, "students"]), {"file": sheet})["Location"]
    assert client.post(steps, {"action": "check"}).context["problems"] == []
    client.post(steps, {"action": "import"})
    assert sorted(on_the_list(talk)) == ["Asha Rao", "Ravi Kumar"]
    assert how_many(list_to_tick(talk)) == {"here": 2, "total": 2} and talk.registrations.count() == 2
