import re
from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.core import mail
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from access.services import give_job
from events.models import Event
from mailer.models import OutboxEmail
from people.models import Person
from teams.services import set_rules


@pytest.fixture
def make_person(db):
    counter = {"n": 0}

    def make(**kwargs):
        counter["n"] += 1
        n = counter["n"]
        defaults = {
            "email": f"person{n}@example.com",
            "full_name": f"Person {n}",
            "phone": f"98765432{n:02d}",
            "institution": "Somewhere College",
            "profile_completed_at": timezone.now(),
        }
        defaults.update(kwargs)
        return Person.objects.create_user(**defaults)

    return make


@pytest.fixture
def admin_user(make_person):
    person = make_person(full_name="Admin Example", is_staff=True)
    person.groups.add(Group.objects.get(name="Admin"))
    return person


@pytest.fixture
def superuser(make_person):
    return make_person(full_name="Root", is_staff=True, is_superuser=True)


@pytest.fixture
def organiser(make_person):
    """Runs the event below and no other."""
    return make_person(full_name="Organiser One")


@pytest.fixture
def make_event(db):
    """An event with a pass for everyone. kind="hackathon" (or "session", "ideathon", "pitching") makes one of another kind, and
    teams=(2, 4) says how big its teams are."""

    def make(*, kind="normal", teams=None, **kwargs):
        now = timezone.now()
        defaults = {
            "kind_id": kind,
            "title": "Pitch Day",
            "slug": f"pitch-day-{Event.objects.count() + 1}",
            "starts_at": now + timedelta(days=3),
            "ends_at": now + timedelta(days=3, hours=3),
            "status": Event.Status.PUBLISHED,
        }
        defaults.update(kwargs)
        event = Event.objects.create(**defaults)
        if teams:
            set_rules(event, smallest=teams[0], largest=teams[1])
        return event

    return make


@pytest.fixture
def event(make_event, organiser):
    event = make_event()
    give_job(event, organiser, "organiser")
    return event


class Visitor:
    """Someone on the sign-in page, whose emails go out at once."""

    password = "Correct-Horse-Battery-9"

    def __init__(self, browser, on_commit):
        self.browser, self.on_commit = browser, on_commit

    def post(self, page, **data):
        with self.on_commit(execute=True):
            return self.browser.post(reverse(page), data)

    def ask_code(self, email, **data):
        return self.post("signin_code", email=email, **data)

    @property
    def last_code(self):
        return re.match(r"\d{6}", mail.outbox[-1].body)[0]

    def type_code(self, code=None, **data):
        return self.post("account_confirm_login_code", code=code or self.last_code, **data)

    def choose_password(self, **data):
        """The last page. Someone new gives their name there too."""
        return self.post("password_change", password=self.password, **data)

    def come_in_with_a_code(self, email, **data):
        """All three pages of the second door."""
        for response in (self.ask_code(email), self.type_code(), self.choose_password(**data)):
            assert response.status_code == 302, response.content.decode()[-3000:]
        return self.person

    def sign_in(self, login, password=None, **data):
        return self.post("signin", login=login, password=password or self.password, **data)

    @property
    def person(self):
        """Who the site thinks they are."""
        return Person.objects.filter(pk=self.browser.session.get("_auth_user_id")).first()

    @property
    def codes_sent(self):
        return OutboxEmail.objects.filter(kind="code").count()


@pytest.fixture
def visitor(client, db, django_capture_on_commit_callbacks):
    cache.clear()  # nobody has used up a limit yet
    yield Visitor(client, django_capture_on_commit_callbacks)
    cache.clear()
