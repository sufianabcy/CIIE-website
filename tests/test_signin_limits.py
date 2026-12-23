"""The limits on wrong passwords and codes: each visitor counts for themselves, and a full hall fits."""

import time

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from mailer.models import OutboxEmail
from people import views

PASSWORD = "Correct-Horse-Battery-9"


@pytest.fixture(autouse=True)
def nothing_counted_yet():
    cache.clear()
    yield
    cache.clear()


def visitor(n):
    """Everyone reaches the site through the same proxy, which passes on their own address."""
    return {"REMOTE_ADDR": "172.18.0.5", "HTTP_X_FORWARDED_FOR": f"49.37.1.{n}"}


def test_wrong_passwords_of_one_visitor_never_stop_another(client, make_person, monkeypatch):
    monkeypatch.setattr(views, "WRONG_PASSWORDS_PER_HOUR", 5)
    person = make_person(email="me@example.com")
    person.set_password(PASSWORD)
    person.save()
    for _ in range(5):
        client.post(reverse("signin"), {"login": "nobody@example.com", "password": "wrong"}, **visitor(1))
    right = {"login": person.email, "password": PASSWORD}
    assert "Too many wrong tries from this network" in client.post(reverse("signin"), right, **visitor(1)).content.decode()
    assert client.post(reverse("signin"), right, **visitor(2)).status_code == 302


def test_wrong_passwords_are_forgotten_when_the_hour_is_over(client, db, monkeypatch):
    monkeypatch.setattr(views, "WRONG_PASSWORDS_PER_HOUR", 1)
    hour = (int(time.time()) // 3600 + 1) * 3600
    refused = []
    for seconds in (0, 3599, 3600):
        monkeypatch.setattr(time, "time", lambda seconds=seconds: hour + seconds)
        page = client.post(reverse("signin"), {"login": "nobody@example.com", "password": "wrong"}).content.decode()
        refused.append("Too many wrong tries from this network" in page)
    assert refused == [False, True, False]


def test_a_full_hall_can_register_at_once(db, django_capture_on_commit_callbacks):
    """Forty people behind one campus address, in the same minute."""
    for n in range(40):
        with django_capture_on_commit_callbacks(execute=True):
            response = Client().post(reverse("signin"), {"mode": "register", "email": f"new{n}@example.com"}, **visitor(1))
        assert response.status_code == 302, n
    assert OutboxEmail.objects.filter(kind="code").count() == 40


def test_asking_for_codes_too_quickly_shows_a_friendly_page(client, make_person, django_capture_on_commit_callbacks):
    make_person(email="me@example.com")
    pages = []
    for _ in range(6):
        with django_capture_on_commit_callbacks(execute=True):
            pages.append(client.post(reverse("account_reset_password"), {"email": "me@example.com"}))
    assert [page.status_code for page in pages] == [302] * 5 + [429]
    assert "Please wait a minute" in pages[-1].content.decode() and "check your Spam or Junk folder" in pages[-1].content.decode()
