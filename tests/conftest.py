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
from registrations.models import Registration
from registrations.services import add_person
from teams.services import join, new_team, set_rules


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
    """An event with a pass for everyone, in three days, from 10 AM to 1 PM. kind="hackathon" (or "session", "ideathon",
    "pitching") makes one of another kind, and teams=(2, 4) says how big its teams are."""

    def make(*, kind="normal", teams=None, **kwargs):
        morning = timezone.localtime().replace(hour=10, minute=0, second=0, microsecond=0)
        defaults = {
            "kind_id": kind,
            "title": "Pitch Day",
            "slug": f"pitch-day-{Event.objects.count() + 1}",
            "starts_at": morning + timedelta(days=3),
            "ends_at": morning + timedelta(days=3, hours=3),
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


@pytest.fixture
def judge_at(make_person):
    """A new judge: judge_at(event, "Prof. Asha")."""
    return lambda event, name="Prof. One": give_job(event, make_person(full_name=name), "judge")[0]


@pytest.fixture
def place_of(make_person):
    """The place that somebody with this name gets at an event."""

    def make(event, person_name):
        return add_person(event, make_person(full_name=person_name), source=Registration.Source.IMPORT, by=None).registration

    return make


@pytest.fixture
def team_of(place_of):
    """A new team of somebody with this name, and their place."""

    def make(event, person_name, team_name):
        place, team = place_of(event, person_name), new_team(event, team_name)
        join(place, team)
        return team, place

    return make


@pytest.fixture
def page_of(client):
    """A page as this person sees it, or what it says after they sent something."""

    def look(person, name, *args, send=None, query=""):
        client.force_login(person)
        url = reverse(name, args=args) + query
        response = client.get(url, follow=True) if send is None else client.post(url, send, follow=True)
        return response.content.decode() if response.status_code == 200 else response.status_code

    return look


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
