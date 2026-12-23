"""New registration, sign-in and forgotten passwords open the account someone already has, with one code and never a second account."""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from allauth.account.models import EmailAddress
from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from checkin.models import CheckIn
from checkin.services import walk_in
from mailer.models import OutboxEmail
from people.finder import find_or_create
from people.models import Person
from people.services import issue_temp_password

ID, KL_EMAIL, GMAIL = "2300045678", "2300045678@kluniversity.in", "asha@gmail.com"
PASSWORD = "Correct-Horse-Battery-9"


@pytest.fixture(autouse=True)
def no_limits_left_over():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def send(client, django_capture_on_commit_callbacks):
    """Post a form that may email a code, and let the email go out."""

    def post(name, **data):
        with django_capture_on_commit_callbacks(execute=True):
            return client.post(reverse(name), data)

    return post


def register(send, email, **extra):
    return send("signin", mode="register", email=email, **extra)


def last_code():
    return re.search(r"^\s*([A-Z0-9]{3,4}-?[A-Z0-9]{3,4})\s*$", mail.outbox[-1].body, re.MULTILINE)[1]


def codes_sent():
    return OutboxEmail.objects.filter(kind="code").count()


def type_code_and_password(send):
    """The two pages after the email, for an account that is already here."""
    assert send("account_confirm_password_reset_code", code=last_code())["Location"].endswith(reverse("account_complete_password_reset"))
    return send("account_complete_password_reset", password1=PASSWORD, password2=PASSWORD)


def signed_in(client):
    return Person.objects.filter(pk=client.session.get("_auth_user_id")).first()


def own_password(person):
    person.set_password(PASSWORD)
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
    return walk_in(event, name="Asha Rao", email="", kl_id=ID, phone="", kind=CheckIn.Method.WALK_IN, by=event.coordinators.get()).registration.person


def from_an_older_walk_in_desk(event):
    """Made before students signed in with their KL email: the Gmail typed at the desk is on the account."""
    person = Person.objects.create_user(email=GMAIL, full_name="Asha Rao", student_id=ID, source=Person.Source.WALK_IN)
    EmailAddress.objects.create(user=person, email=GMAIL, primary=True)
    return person


ADDED = [from_a_sheet, from_a_sheet_with_a_temporary_password, from_the_walk_in_desk, from_an_older_walk_in_desk]


@pytest.mark.parametrize("added", ADDED, ids=lambda f: f.__name__)
@pytest.mark.parametrize("page", ["New registration", "Forgot password"])
def test_someone_added_by_the_organisers_opens_that_account_with_one_code(client, send, event, added, page):
    person, before = added(event), Person.objects.count()
    if page == "New registration":
        response = register(send, " 2300045678@KLUniversity.in ")
    else:
        response = send("account_reset_password", email="2300045678@KLUniversity.in")
    assert response["Location"].startswith(reverse("account_confirm_password_reset_code"))
    assert mail.outbox[-1].to == [KL_EMAIL]
    assert type_code_and_password(send).status_code == 302
    assert signed_in(client) == person and Person.objects.count() == before
    assert codes_sent() == 1  # one code proves the address and signs them in
    person.refresh_from_db()
    assert person.check_password(PASSWORD) and not person.must_change_password
    assert (person.email, person.kl_email, person.student_id, person.is_kl_verified) == (KL_EMAIL, KL_EMAIL, ID, True)
    assert EmailAddress.objects.get(user=person, primary=True).email == KL_EMAIL


def test_the_first_address_they_prove_replaces_the_one_an_organiser_typed(client, send, event):
    """What was typed at the desk may be somebody else's address, so it can't open the account any more."""
    person = from_an_older_walk_in_desk(event)
    register(send, KL_EMAIL)
    type_code_and_password(send)
    client.logout()
    person.refresh_from_db()
    assert person.contact_email == GMAIL
    page = send("account_reset_password", email=GMAIL).content.decode()
    assert "This email is saved for you, but you sign in with a different one." in page and codes_sent() == 1
    # It still tells us who is typing their password.
    assert client.post(reverse("signin"), {"login": GMAIL, "password": PASSWORD}).status_code == 302 and signed_in(client) == person


def test_an_address_an_organiser_wrote_down_asks_for_the_one_they_sign_in_with(client, send, event):
    person = from_a_sheet(event)
    page = register(send, GMAIL).content.decode()
    assert "You may already have an account" in page and "it is the KL email, like" in page
    assert "Asha" not in page and ID not in page  # it never says who
    assert codes_sent() == 0 and Person.objects.filter(email=GMAIL).count() == 0
    register(send, KL_EMAIL)
    type_code_and_password(send)
    assert signed_in(client) == person


def test_saying_it_is_not_them_makes_a_new_account(client, send, event):
    person, before = from_a_sheet(event), Person.objects.count()
    page = register(send, GMAIL).content.decode()
    assert re.search(r'<button[^>]*name="new_account" value="1"[^>]*>That isn\'t me\.', page)
    assert register(send, GMAIL, new_account="1")["Location"].startswith(reverse("account_email_verification_sent"))
    send("account_email_verification_sent", code=last_code())
    new = signed_in(client)
    assert new != person and new.email == GMAIL and Person.objects.count() == before + 1 and codes_sent() == 1
    person.refresh_from_db()
    assert (person.email, person.contact_email, person.student_id) == (KL_EMAIL, GMAIL, ID)


def test_coming_back_after_a_code_nobody_typed_is_the_same_account(client, send, db):
    register(send, "Late@Example.com")
    client.logout()
    cache.clear()
    register(send, "late@example.com")
    type_code_and_password(send)
    assert Person.objects.count() == 1 and signed_in(client).email == "late@example.com"


def test_a_note_of_a_mistyped_address_does_not_stop_its_owner(client, send, make_person):
    """An admin corrected the email of someone else since: the owner of the old one can register."""
    other = make_person(email="right@example.com", full_name="Other")
    EmailAddress.objects.create(user=other, email="owner@example.com", primary=True)
    assert "You may already have an account" in register(send, "owner@example.com").content.decode()
    register(send, "owner@example.com", new_account="1")
    send("account_email_verification_sent", code=last_code())
    assert signed_in(client).email == "owner@example.com" and signed_in(client) != other


# --- People who already use their account ---------------------------------------------------------


@pytest.fixture
def gmail_user(make_person):
    """Signs in with Gmail, and an organiser typed their KL ID."""
    person = own_password(make_person(full_name="Asha Rao", email=GMAIL, student_id=ID))
    EmailAddress.objects.create(user=person, email=GMAIL, primary=True, verified=True)
    return person


def test_a_kl_id_someone_typed_never_opens_an_account_in_use(client, send, gmail_user):
    """The ID may be mistyped, and its real owner has the KL email: they must not get in to this account."""
    page = client.get(register(send, KL_EMAIL)["Location"]).content.decode()
    assert "You already have an account with this email. Sign in with your password" in page
    page = send("account_reset_password", email=KL_EMAIL).content.decode()
    assert "Your KL ID is on an account that signs in with another email." in page
    gmail_user.set_unusable_password()  # the same for an account that has no password
    gmail_user.save()
    assert "Your KL ID is on an account that signs in with another email." in register(send, KL_EMAIL).content.decode()
    assert codes_sent() == 0 and Person.objects.count() == 1


def test_forgot_password_says_why_an_email_opens_nothing(client, send, make_person):
    assert "No account has this email. New here? Choose New registration." in send("account_reset_password", email="who@example.com").content.decode()
    make_person(email="off@example.com", is_active=False)
    assert "This account is switched off." in send("account_reset_password", email="off@example.com").content.decode()
    assert "This account is switched off." in register(send, "off@example.com").content.decode()
    assert codes_sent() == 0


@pytest.mark.parametrize("typed", [KL_EMAIL, " 2300045678@KLUNIVERSITY.IN", GMAIL, ID, "2300045678.0", "Work@Example.com", "klf100", "s2abcde"])
def test_the_password_box_takes_any_email_or_id_of_theirs(client, make_person, typed):
    person = own_password(make_person(email="main@example.com", kl_email=KL_EMAIL, student_id=ID, contact_email=GMAIL, employee_id="KLF100", login_id="S2ABCDE"))
    EmailAddress.objects.create(user=person, email="work@example.com", verified=True)
    client.post(reverse("signin"), {"login": typed, "password": PASSWORD})
    assert signed_in(client) == person


def test_an_address_written_down_for_two_people_signs_neither_in(client, make_person):
    for n in (1, 2):
        own_password(make_person(contact_email="lab@example.com", student_id=f"230001111{n}"))
    page = client.post(reverse("signin"), {"login": "lab@example.com", "password": PASSWORD}).content.decode()
    assert "match" in page and signed_in(client) is None


def test_an_old_sign_in_email_that_was_never_proved_still_works_with_the_password(client, send, make_person):
    """Before that, adding a KL email swapped the sign-in email without a word. The old one is only a note on the account."""
    person = own_password(make_person(email="raju@kluniversity.in", kl_email="raju@kluniversity.in", kind="faculty"))
    EmailAddress.objects.create(user=person, email="raju@kluniversity.in", primary=True, verified=True)
    EmailAddress.objects.create(user=person, email="raju@gmail.com")
    assert "You may already have an account" in register(send, "raju@gmail.com").content.decode()
    client.post(reverse("signin"), {"login": "raju@gmail.com", "password": PASSWORD})
    assert signed_in(client) == person and codes_sent() == 0


def test_the_emails_page_lists_each_address_with_what_can_be_done(client, send, gmail_user):
    EmailAddress.objects.create(user=gmail_user, email="work@example.com", verified=True)
    EmailAddress.objects.create(user=gmail_user, email="old@example.com")
    client.force_login(gmail_user)
    page = client.get(reverse("account_email")).content.decode()
    rows = {re.search(r'value="([^"]+@[^"]+)"', row)[1]: re.findall(r'name="action_(\w+)"', row) for row in page.split('class="reg-row"')[1:]}
    assert rows == {GMAIL: [], "work@example.com": ["primary", "remove"], "old@example.com": ["send", "remove"]}
    send("account_email", action_primary="", email="work@example.com")
    send("account_email", action_remove="", email="old@example.com")
    gmail_user.refresh_from_db()
    assert gmail_user.email == "work@example.com"
    assert set(EmailAddress.objects.filter(user=gmail_user).values_list("email", flat=True)) == {GMAIL, "work@example.com"}


def test_the_code_page_says_what_the_code_is_for(client, send, gmail_user):
    assert "choose a password" in client.get(register(send, "new@example.com")["Location"]).content.decode()
    client.logout()
    client.force_login(gmail_user)
    send("account_email", action_add="", email="work@example.com")
    page = client.get(reverse("account_email_verification_sent")).content.decode()
    assert "Type it below to add this email to your account." in page and "Student or faculty" not in page
    assert send("account_email_verification_sent", code=last_code())["Location"] == reverse("profile")


def test_a_kl_email_of_another_account_cannot_be_added(client, send, event, make_person):
    from_a_sheet(event)
    me = own_password(make_person(email="me@example.com"))
    client.force_login(me)
    page = send("account_email", action_add="", email=KL_EMAIL).content.decode()
    assert "This email belongs to another account, maybe one the organisers made for you." in page and codes_sent() == 0


def test_two_old_accounts_of_one_student_do_not_stop_a_sign_in(client, send, gmail_user):
    """From before: a second account with the KL email, while the first one has the KL ID."""
    second = Person.objects.create_user(email=KL_EMAIL, must_change_password=True)
    EmailAddress.objects.create(user=second, email=KL_EMAIL, primary=True, verified=True)
    register(send, KL_EMAIL)
    assert type_code_and_password(send).status_code == 302
    assert signed_in(client) == second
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
    apps = ("checkin", "events", "hackathon", "mailer", "ops", "people", "registrations", "results", "sqlconsole")
    found = {str(path.relative_to(root)) for app in apps for path in (root / app).rglob("*.py")
             if "migrations" not in path.parts and asks.search(path.read_text())}
    assert found <= allowed
