"""Whichever email or ID someone types, the sign-in page opens the account they already have, with one code and never a second account."""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from allauth.account.models import EmailAddress
from django.conf import settings
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from checkin.models import CheckIn
from checkin.services import walk_in
from people.finder import find_or_create
from people.models import Person
from people.services import issue_temp_password

ID, KL_EMAIL, GMAIL = "2300045678", "2300045678@kluniversity.in", "asha@gmail.com"


def own_password(person):
    person.set_password("Correct-Horse-Battery-9")
    person.save()
    return person


# --- People the organisers added, and nobody has signed in as yet --------------------------------


def from_a_sheet(event):
    return find_or_create(name="Asha Rao", student_id=ID, email=GMAIL).person


def from_a_sheet_with_a_temporary_password(event):
    person = from_a_sheet(event)
    issue_temp_password(person, timezone.now() + timedelta(days=7))
    return person


def from_the_walk_in_desk(event):
    return walk_in(event, name="Asha Rao", email="", kl_id=ID, phone="", kind=CheckIn.Method.WALK_IN, by=event.jobs.organisers().get().person).registration.person


def from_an_older_walk_in_desk(event):
    """Made before students signed in with their KL email: the Gmail typed at the desk is on the account."""
    person = Person.objects.create_user(email=GMAIL, full_name="Asha Rao", student_id=ID, source=Person.Source.WALK_IN)
    EmailAddress.objects.create(user=person, email=GMAIL, primary=True)
    return person


ADDED = [from_a_sheet, from_a_sheet_with_a_temporary_password, from_the_walk_in_desk, from_an_older_walk_in_desk]


@pytest.mark.parametrize("added", ADDED, ids=lambda f: f.__name__)
@pytest.mark.parametrize("typed", [" 2300045678@KLUniversity.in ", ID, "2300045678.0"], ids=["KL email", "KL ID", "ID from a sheet"])
def test_someone_added_by_the_organisers_opens_that_account_with_one_code(visitor, event, added, typed):
    person, before = added(event), Person.objects.count()
    assert visitor.come_in_with_a_code(typed) == person and Person.objects.count() == before
    assert mail.outbox[-1].to == [KL_EMAIL] and visitor.codes_sent == 1  # one code proves the address and signs them in
    person.refresh_from_db()
    assert person.check_password(visitor.password) and not person.must_change_password
    assert (person.email, person.kl_email, person.student_id, person.is_kl_verified) == (KL_EMAIL, KL_EMAIL, ID, True)
    assert EmailAddress.objects.get(user=person, primary=True).email == KL_EMAIL


def test_the_first_address_they_prove_replaces_the_one_an_organiser_typed(client, visitor, event):
    """What was typed at the desk may be somebody else's address, so it can't open the account any more."""
    person = from_an_older_walk_in_desk(event)
    visitor.come_in_with_a_code(KL_EMAIL)
    client.logout()
    person.refresh_from_db()
    assert person.contact_email == GMAIL
    assert "You may already have an account." in visitor.ask_code(GMAIL).content.decode() and visitor.codes_sent == 1
    # It still tells us who is typing their password.
    assert visitor.sign_in(GMAIL).status_code == 302 and visitor.person == person


def test_an_address_an_organiser_wrote_down_asks_for_the_one_they_sign_in_with(visitor, event):
    person = from_a_sheet(event)
    page = visitor.ask_code(GMAIL).content.decode()
    assert page.count("This email is saved for someone who signs in with a different one. If that is you, type your KL ID or KL email here") == 1
    assert "Asha" not in page and ID not in page  # it never says who
    assert visitor.codes_sent == 0 and Person.objects.filter(email=GMAIL).count() == 0
    assert visitor.come_in_with_a_code(ID) == person


def test_saying_it_is_not_them_makes_a_new_account(visitor, event):
    person, before = from_a_sheet(event), Person.objects.count()
    page = visitor.ask_code(GMAIL).content.decode()
    assert re.search(r'<button[^>]*name="not_them" value="1"[^>]*>That isn\'t me\.', page)
    visitor.ask_code(GMAIL, not_them="1")
    visitor.type_code()
    new = visitor.person
    assert new != person and new.email == GMAIL and Person.objects.count() == before + 1 and visitor.codes_sent == 1
    person.refresh_from_db()
    assert (person.email, person.contact_email, person.student_id) == (KL_EMAIL, GMAIL, ID)


def test_coming_back_after_a_code_nobody_typed_is_the_same_account(client, visitor):
    visitor.ask_code("Late@Example.com")
    client.logout()
    person = visitor.come_in_with_a_code("late@example.com", full_name="Late", role="student")
    assert person.email == "late@example.com" and Person.objects.count() == 1


def test_a_note_of_a_mistyped_address_does_not_stop_its_owner(visitor, make_person):
    """An admin corrected the email of someone else since: the owner of the old one can make an account."""
    other = make_person(email="right@example.com", full_name="Other")
    EmailAddress.objects.create(user=other, email="owner@example.com", primary=True)
    assert "You may already have an account" in visitor.ask_code("owner@example.com").content.decode()
    visitor.ask_code("owner@example.com", not_them="1")
    visitor.type_code()
    assert visitor.person.email == "owner@example.com" and visitor.person != other


# --- People who already use their account ---------------------------------------------------------


@pytest.fixture
def gmail_user(make_person):
    """Signs in with Gmail, and an organiser typed their KL ID."""
    person = own_password(make_person(full_name="Asha Rao", email=GMAIL, student_id=ID))
    EmailAddress.objects.create(user=person, email=GMAIL, primary=True, verified=True)
    return person


def test_a_kl_id_someone_typed_never_opens_an_account_in_use(visitor, gmail_user):
    """The ID may be mistyped, and its real owner has the KL email: they must not get in to this account."""
    for typed in (KL_EMAIL, ID):
        assert "Your KL ID is on an account that signs in with another email." in visitor.ask_code(typed).content.decode()
    gmail_user.set_unusable_password()  # the same for an account that has no password
    gmail_user.save()
    assert "Your KL ID is on an account that signs in with another email." in visitor.ask_code(KL_EMAIL, not_them="1").content.decode()
    assert visitor.codes_sent == 0 and Person.objects.count() == 1


@pytest.mark.parametrize("typed", [KL_EMAIL, " 2300045678@KLUNIVERSITY.IN", GMAIL, ID, "2300045678.0", "Work@Example.com", "klf100", "s2abcde"])
def test_the_password_box_takes_any_email_or_id_of_theirs(visitor, make_person, typed):
    person = own_password(make_person(email="main@example.com", kl_email=KL_EMAIL, student_id=ID, contact_email=GMAIL, employee_id="KLF100", login_id="S2ABCDE"))
    EmailAddress.objects.create(user=person, email="work@example.com", verified=True)
    visitor.sign_in(typed)
    assert visitor.person == person


def test_an_address_written_down_for_two_people_signs_neither_in(visitor, make_person):
    for n in (1, 2):
        own_password(make_person(contact_email="lab@example.com", student_id=f"230001111{n}"))
    assert "match" in visitor.sign_in("lab@example.com").content.decode() and visitor.person is None


def test_an_old_sign_in_email_that_was_never_proved_still_works_with_the_password(visitor, make_person):
    """Before that, adding a KL email swapped the sign-in email without a word. The old one is only a note on the account."""
    person = own_password(make_person(email="raju@kluniversity.in", kl_email="raju@kluniversity.in", kind="faculty"))
    EmailAddress.objects.create(user=person, email="raju@kluniversity.in", primary=True, verified=True)
    EmailAddress.objects.create(user=person, email="raju@gmail.com")
    assert "You may already have an account" in visitor.ask_code("raju@gmail.com").content.decode()
    visitor.sign_in("raju@gmail.com")
    assert visitor.person == person and visitor.codes_sent == 0


def test_the_emails_page_lists_each_address_with_what_can_be_done(client, visitor, gmail_user):
    EmailAddress.objects.create(user=gmail_user, email="work@example.com", verified=True)
    EmailAddress.objects.create(user=gmail_user, email="old@example.com")
    client.force_login(gmail_user)
    page = client.get(reverse("account_email")).content.decode()
    rows = {re.search(r'value="([^"]+@[^"]+)"', row)[1]: re.findall(r'name="action_(\w+)"', row) for row in page.split('class="reg-row"')[1:]}
    assert rows == {GMAIL: [], "work@example.com": ["primary", "remove"], "old@example.com": ["send", "remove"]}
    visitor.post("account_email", action_primary="", email="work@example.com")
    visitor.post("account_email", action_remove="", email="old@example.com")
    gmail_user.refresh_from_db()
    assert gmail_user.email == "work@example.com"
    assert set(EmailAddress.objects.filter(user=gmail_user).values_list("email", flat=True)) == {GMAIL, "work@example.com"}


def test_a_kl_email_of_another_account_cannot_be_added(client, visitor, event, make_person):
    from_a_sheet(event)
    me = own_password(make_person(email="me@example.com"))
    client.force_login(me)
    page = visitor.post("account_email", action_add="", email=KL_EMAIL).content.decode()
    assert "This email belongs to another account, maybe one the organisers made for you." in page and visitor.codes_sent == 0


def test_two_old_accounts_of_one_student_do_not_stop_a_sign_in(visitor, gmail_user):
    """From before: a second account with the KL email, while the first one has the KL ID."""
    second = Person.objects.create_user(email=KL_EMAIL, must_change_password=True)
    EmailAddress.objects.create(user=second, email=KL_EMAIL, primary=True, verified=True)
    assert visitor.come_in_with_a_code(KL_EMAIL, full_name="Asha Rao") == second
    second.refresh_from_db()
    assert not second.is_kl_verified and second.student_id == ""  # an admin decides which of the two stays


# --- One finder -----------------------------------------------------------------------------------


def test_nothing_else_looks_people_up_by_email_or_id():
    """Two pages that look someone up in different ways can disagree about who they are, so only the finder does."""
    asks = re.compile(r"\b(?:filter|get|exclude|get_or_create|update_or_create|Q)\([^)]*\b(?:person__|user__)?"
                      r"(?:email|kl_email|contact_email|student_id|employee_id|login_id)(?:__\w+)?\s*=")
    allowed = {
        "people/finder.py", "people/services.py",  # the finder, and the notes of proved addresses
        "people/models.py",  # signing in by the main email, which Django itself asks for
        "checkin/services.py",  # the door's search box: only people registered for that event
        "ops/management/commands/seed_demo.py", "ops/management/commands/ensure_admin.py",
    }
    root = Path(settings.BASE_DIR)
    apps = ("access", "checkin", "events", "hackathon", "home", "mailer", "ops", "people", "registrations", "results", "sqlconsole", "teams")
    found = {str(path.relative_to(root)) for app in apps for path in (root / app).rglob("*.py")
             if "migrations" not in path.parts and asks.search(path.read_text())}
    assert found <= allowed
