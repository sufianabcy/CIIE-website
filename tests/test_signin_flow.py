"""The sign-in page has two doors: a password, or an emailed code for someone new and for a forgotten password."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from hackathon import services as hackathon_services
from ops.models import SiteSettings
from people import services
from people.models import Person
from people.services import MAX_FAILED_SIGNINS, issue_temp_password


def own_password(person, password="Correct-Horse-Battery-9"):
    person.set_password(password)
    person.save()
    return person


def words(response):
    return response.content.decode()


# --- The page itself ------------------------------------------------------------------------------


def test_the_page_has_two_doors_and_the_one_you_came_for_is_first(client, db):
    for name, first, second in [("signin", "door-password", "door-code"), ("signin_code", "door-code", "door-password")]:
        page = words(client.get(reverse(name)))
        assert 0 < page.index(f'id="{first}"') < page.index(f'id="{second}"')
        assert 'name="password"' in page and 'name="email"' in page and "or continue" not in page.lower()


@pytest.mark.parametrize(("old", "new"), [
    ("/signin/?mode=register&next=/events/", "/signin/code/?next=%2Fevents%2F"),
    ("/signin/password/?next=/faculty/", "/signin/?next=/faculty/"),
    ("/accounts/login/", "/signin/"),
    ("/accounts/signup/", "/signin/code/"),
    ("/accounts/password/reset/", "/signin/code/"),
    ("/accounts/password/reset/key/", "/signin/code/"),
])
def test_older_links_open_the_right_door(client, db, old, new):
    assert client.get(old)["Location"] == new


def test_someone_signed_in_already_goes_on(client, make_person):
    client.force_login(make_person())
    for name in ("signin", "signin_code"):
        assert client.get(reverse(name) + "?next=/events/")["Location"] == "/events/"
        assert client.get(reverse(name))["Location"] == reverse("my_registrations")


# --- The second door: an emailed code -------------------------------------------------------------


def test_a_new_student_makes_an_account_in_three_pages(client, visitor):
    visitor.ask_code("New.Student@Example.com")
    person = Person.objects.get(email="new.student@example.com")
    assert person.must_change_password and not person.has_usable_password() and visitor.person is None
    assert "Step 2 of 3" in words(client.get(reverse("account_confirm_login_code")))
    # The code signs them in, but no page opens before the last one is done.
    visitor.type_code()
    assert visitor.person == person
    page = client.get(reverse("my_registrations"))
    assert page["Location"] == reverse("password_change") + "?next=%2Fme%2F"
    page = words(client.get(page["Location"]))
    assert "Step 3 of 3" in page and "Tell us who you are" in page and 'name="current"' not in page and "is confirmed" not in page
    page = words(visitor.choose_password(full_name="", role=""))
    assert page.count("This field is required.") == 2 and not visitor.person.has_usable_password()
    assert visitor.choose_password(full_name="  New   Student ", role="student")["Location"] == reverse("my_registrations")
    assert "Your account is ready." in words(client.get(reverse("my_registrations")))
    person.refresh_from_db()
    assert (person.full_name, person.kind, person.must_change_password, person.profile_complete) == ("New Student", "student", False, False)
    # Next time: email and password, and no code is emailed.
    client.logout()
    assert visitor.sign_in("new.student@example.com")["Location"] == reverse("my_registrations") and visitor.codes_sent == 1


def test_the_rest_of_the_details_come_with_the_first_event(client, visitor, event):
    register = reverse("register", args=[event.slug])
    person = visitor.come_in_with_a_code("2300031234@kluniversity.in", full_name="Asha Rao", next=register)
    asked = client.get(register)["Location"]
    assert asked == reverse("profile") + "?next=" + register.replace("/", "%2F")
    page = words(client.get(asked))
    assert "Your details" in page and 'value="Asha Rao"' in page and 'value="KL University"' in page and 'name="designation"' not in page
    details = {"full_name": "Asha Rao", "phone": "9876543210", "institution": "KL University", "branch": "CSE", "year_of_study": "2", "next": register}
    assert "Type a phone number with 10 to 15 digits." in words(client.post(reverse("profile"), details | {"phone": "12345"}))
    assert client.post(reverse("profile"), details)["Location"] == register
    assert client.get(register).status_code == 200
    person.refresh_from_db()
    assert person.profile_complete and (person.phone, person.branch) == ("9876543210", "CSE")


def test_a_kl_id_email_is_a_students_so_the_page_does_not_ask(client, visitor):
    visitor.ask_code("2300031234")
    visitor.type_code()
    page = words(client.get(reverse("password_change")))
    assert 'name="full_name"' in page and "faculty?" not in page and 'name="role"' not in page


def test_a_new_faculty_member_waits_for_an_admin(client, visitor, event):
    from hackathon.models import FacultyRequest

    visitor.ask_code("dr.new@kluniversity.in")
    visitor.type_code()
    asked = visitor.choose_password(full_name="Dr. New", role="faculty", next=event.get_absolute_url())["Location"]
    assert asked.startswith(reverse("faculty_register") + "?next=")
    page = words(client.get(asked))
    assert 'value="Dr. New"' in page and 'name="employee_id"' in page and 'name="institution"' not in page
    response = client.post(asked, {"full_name": "Dr. New", "employee_id": "KLF900", "department": "CSE",
                                   "designation": "Assistant Professor", "phone": "9876543210"})
    assert response["Location"] == event.get_absolute_url()
    assert "Waiting for an admin" in words(client.get(reverse("faculty_register")))
    person = visitor.person
    req = FacultyRequest.objects.get(person=person)
    assert req.status == FacultyRequest.Status.PENDING and req.employee_id == "KLF900"
    # Nothing is granted until an admin approves, and nothing is asked twice.
    assert not person.is_faculty and person.kind == Person.Kind.STUDENT and person.profile_complete
    assert person.faculty_pending and person.designation == "Assistant Professor"
    profile = words(client.get(reverse("profile")))
    assert 'name="institution"' not in profile and "Department" in profile


def test_a_forgotten_password(client, visitor, make_person):
    """The code lifts the lock of too many wrong passwords, and the old password stops working."""
    person = make_person(email="locked@example.com")
    temp = issue_temp_password(person, timezone.now() + timedelta(days=1))
    for _ in range(MAX_FAILED_SIGNINS):
        visitor.sign_in(person.email, "wrong")
    assert "Too many wrong passwords. Get a code" in words(visitor.sign_in(person.email, temp))
    assert visitor.come_in_with_a_code(person.email) == person
    person.refresh_from_db()
    assert person.failed_password_signins == 0 and not person.must_change_password and person.temp_password_expires_at is None
    client.logout()
    assert "match" in words(visitor.sign_in(person.email, temp))
    assert visitor.sign_in(person.email)["Location"] == reverse("my_registrations")


def test_a_code_asks_for_a_password_even_if_they_have_one(client, visitor, make_person):
    person = own_password(make_person(email="has@example.com"), "The-Old-One-77")
    visitor.ask_code("HAS@example.com")
    visitor.type_code(next="/events/")
    page = client.get("/me/")
    assert page["Location"].startswith(reverse("password_change"))
    page = words(client.get(page["Location"]))
    assert "Choose a new password" in page and 'name="current"' not in page and "Sign out instead" in page
    # If they stop here, the old one still works.
    client.logout()
    assert visitor.sign_in("has@example.com", "The-Old-One-77").status_code == 302 and visitor.person == person
    assert client.get("/me/").status_code == 200


def test_where_you_were_going_stays_through_all_three_pages(client, visitor, make_person):
    make_person(email="next@example.com")
    page = visitor.ask_code("next@example.com", next="/events/")
    assert page["Location"] == reverse("account_confirm_login_code") + "?next=%2Fevents%2F"
    assert 'name="next" value="/events/"' in words(client.get(page["Location"]))
    assert visitor.type_code(next="/events/")["Location"] == "/events/"
    page = client.get("/events/")
    assert page["Location"] == reverse("password_change") + "?next=%2Fevents%2F"
    assert 'name="next" value="/events/"' in words(client.get(page["Location"]))
    assert visitor.choose_password(next="/events/")["Location"] == "/events/"


def test_a_wrong_code_and_five_wrong_ones(client, visitor):
    visitor.ask_code("new@example.com")
    right = visitor.last_code
    wrong = "000000" if right != "000000" else "111111"
    assert "That isn&#x27;t the code. Look at the newest email from us." in words(visitor.type_code(wrong))
    for _ in range(4):
        answer = visitor.type_code(wrong)
    page = client.get(answer["Location"], follow=True)
    assert page.redirect_chain[-1][0] == reverse("signin_code") + "?old_code=1"
    assert "Too many wrong codes. Get a new one." in words(page) and "doesn't work any more" not in words(page)
    assert 'value="new@example.com"' in words(page)  # ready to send a new one
    visitor.type_code(right)
    assert visitor.person is None


def test_a_code_stops_working_after_a_quarter_of_an_hour(client, visitor, monkeypatch):
    import time

    visitor.ask_code("new@example.com")
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 15 * 60 + 1)
    page = client.get(visitor.type_code()["Location"], follow=True)
    assert "That code doesn't work any more. Get a new one here." in words(page) and visitor.person is None


def test_a_new_code_takes_the_place_of_the_old_one(client, visitor):
    visitor.ask_code("new@example.com")
    first = visitor.last_code
    assert "Send a new code" in words(client.get(reverse("account_confirm_login_code")))
    while visitor.last_code == first:
        visitor.ask_code("new@example.com")
    second = visitor.last_code
    visitor.type_code(first)
    assert visitor.person is None
    visitor.type_code(f" {second[:3]} {second[3:]} ")  # the spaces some people type don't matter
    assert visitor.person.email == "new@example.com"


def test_the_email_starts_with_the_code_and_the_subject_does_not_show_it(visitor):
    visitor.ask_code("new@example.com")
    letter, code = mail.outbox[-1], visitor.last_code
    assert letter.body.startswith(f"{code} is your KL-CIIE code.") and "15 minutes" in letter.body
    assert letter.subject == "[KL-CIIE] Your code" and "from !" not in letter.body


@pytest.mark.parametrize(("typed", "says"), [
    ("someone", "Type your whole email, like you@example.com, or your KL ID."),
    ("a b@example.com", "Type your whole email, like you@example.com, or your KL ID."),
    ("", "This field is required."),
    ("off@example.com", "This account is switched off. Please ask the organisers."),
])
def test_an_email_that_gets_no_code(visitor, make_person, typed, says):
    make_person(email="off@example.com", is_active=False)
    page = words(visitor.ask_code(typed))
    assert says in page and page.index('id="door-code"') < page.index('id="door-password"') and visitor.codes_sent == 0


def test_new_accounts_can_be_paused(visitor, make_person):
    SiteSettings.load()
    SiteSettings.objects.update(signin_email_code_enabled=False)
    assert "New accounts are paused for a few minutes." in words(visitor.ask_code("new@example.com"))
    assert not Person.objects.filter(email="new@example.com").exists()
    make_person(email="old@example.com")
    assert visitor.come_in_with_a_code("old@example.com").email == "old@example.com"  # they forgot their password


def test_pressing_the_button_twice_makes_one_account(db, monkeypatch):
    first = services.open_account("new@example.com")
    answers = iter([None, first])  # the first press is not finished when the second one looks
    monkeypatch.setattr(services, "account_to_open", lambda *args, **kwargs: next(answers))
    assert services.open_account("new@example.com") == first and Person.objects.count() == 1


# --- The first door: a password -------------------------------------------------------------------


def test_a_wrong_password_keeps_what_they_typed_for_both_doors(client, visitor, make_person):
    own_password(make_person(email="me@example.com"))
    page = words(visitor.sign_in("me@example.com", "wrong"))
    assert "These don&#x27;t match. Try again, or get a code to choose a new password." in page
    assert page.count('value="me@example.com"') == 2 and "value=\"wrong\"" not in page
    assert page.index('id="door-password"') < page.index('id="door-code"')


def test_sign_in_lands_on_the_page_you_work_from(client, visitor, make_event, make_person, coordinator):
    now = timezone.now()
    today = make_event(title="Today", starts_at=now - timedelta(hours=1), ends_at=now + timedelta(hours=2))
    just_over = make_event(title="Just over", starts_at=now - timedelta(hours=8), ends_at=now - timedelta(hours=5))
    long_over = make_event(title="Long over", starts_at=now - timedelta(days=2), ends_at=now - timedelta(days=1))
    admin = make_person(is_staff=True)
    admin.groups.add(Group.objects.get(name="Admin"))
    judge = make_person(is_staff=True)  # judges a hackathon and coordinates events: judging comes first, as before
    judge.groups.add(Group.objects.get(name="Coordinator"))
    hackathon_services.add_faculty(make_event(title="Hack", kind="hackathon"), judge)
    door_today, door_just_over, door_long_over = make_person(), make_person(), make_person()
    today.door_team.add(door_today)
    just_over.door_team.add(door_just_over)
    long_over.door_team.add(door_long_over)
    lands_on = [
        (coordinator, "manage"), (admin, "manage"), (make_person(is_superuser=True, is_staff=True), "manage"),
        (door_today, "manage"), (door_just_over, "manage"), (door_long_over, "my_registrations"),
        (judge, "staff_home"), (make_person(), "my_registrations"),
    ]
    for person, page in lands_on:
        own_password(person)
        response = visitor.sign_in(person.email)
        assert response["Location"] == reverse(page), (person.full_name, page)
        assert client.get(response["Location"]).status_code == 200
        client.logout()


def test_sign_in_keeps_where_you_were_going(client, visitor, make_person):
    person = own_password(make_person(email="next@example.com"))
    assert visitor.sign_in(person.email, next="/me/events/")["Location"] == "/me/events/"
    client.logout()
    assert visitor.sign_in(person.email, next="https://evil.example/")["Location"] == reverse("my_registrations")


# --- Passwords and emails, once signed in ---------------------------------------------------------


def test_changing_a_password_needs_the_one_they_have(client, visitor, make_person):
    person = own_password(make_person(email="change@example.com"), "The-Old-One-77")
    client.force_login(person)
    page = words(client.get(reverse("password_change")))
    assert "Change your password" in page and "The password you have now" in page and "Sign out instead" not in page
    assert "That isn&#x27;t the password you have now." in words(visitor.choose_password(current="nope"))
    person.refresh_from_db()
    assert person.check_password("The-Old-One-77")
    assert visitor.choose_password(current="The-Old-One-77").status_code == 302
    assert client.get(reverse("password_change")).status_code == 200  # still signed in
    client.logout()
    assert visitor.sign_in("change@example.com").status_code == 302


@pytest.mark.parametrize(("password", "says"), [
    ("Rv7#kq2", "It must contain at least 8 characters."), ("12345678", "This password is entirely numeric."),
    ("password1", "This password is too common."), ("newperson@example", "The password is too similar to the email."),
])
def test_a_password_that_is_easy_to_guess(client, visitor, password, says):
    visitor.ask_code("newperson@example.com")
    visitor.type_code()
    page = words(visitor.post("password_change", password=password))
    assert says in page and f'value="{password}"' not in page
    assert not visitor.person.has_usable_password()
    saved = visitor.post("password_change", password="Rv7#kq2m", full_name="New Person", role="student")
    assert saved.status_code == 302 and visitor.person.check_password("Rv7#kq2m")


def test_adding_a_kl_email_keeps_the_email_they_sign_in_with(client, visitor, make_person):
    person = own_password(make_person(full_name="Dr. Raju", email="raju@gmail.com", kind="faculty"))
    visitor.sign_in("raju@gmail.com")
    visitor.post("account_email", action_add="", email="raju@kluniversity.in")
    page = words(client.get(reverse("account_email_verification_sent")))
    assert "We sent six numbers to" in page and "Then this email is on your account." in page
    added = client.get(visitor.post("account_email_verification_sent", code=visitor.last_code)["Location"])
    assert "raju@kluniversity.in is confirmed." in words(added)
    person.refresh_from_db()
    assert (person.email, person.kl_email, person.is_kl_verified) == ("raju@gmail.com", "raju@kluniversity.in", True)
    assert client.get("/me/").status_code == 200  # a code for this asks for no password
    for login in ("raju@gmail.com", "raju@kluniversity.in"):
        client.logout()
        visitor.sign_in(login)
        assert visitor.person == person, login
