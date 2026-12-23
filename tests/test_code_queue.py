"""The code page when codes can't go out at once: it says how long it takes, or that today's emails are used up."""

from datetime import timedelta

import pytest
from django.core import mail
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from mailer.models import OutboxEmail
from mailer.services import send_pending

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def nothing_counted_yet():
    cache.clear()
    yield
    cache.clear()


def emails(n, status, minutes_ago, kind="code"):
    when = timezone.now() - timedelta(minutes=minutes_ago)
    OutboxEmail.objects.bulk_create(OutboxEmail(
        to_email=f"{status}{i}@example.com", subject="Code", text_body="123", kind=kind, priority=1, status=status,
        created_at=when, sent_at=when if status == "sent" else None) for i in range(n))


CODE_PAGE = "account_email_verification_sent"


def register(client, on_commit, email="new@example.com"):
    """Ask for a code, and return the page that waits for it."""
    with on_commit(execute=True):
        assert client.post(reverse("signin"), {"mode": "register", "email": email}).url == reverse(CODE_PAGE)
    return client.get(reverse(CODE_PAGE)).content.decode()


def test_a_code_that_goes_out_at_once(client, django_capture_on_commit_callbacks):
    page = register(client, django_capture_on_commit_callbacks)
    assert "We sent a code to" in page and "Send a new code" in page and "on its way" not in page
    assert [m.to for m in mail.outbox] == [["new@example.com"]]


def test_a_full_line_says_how_long_it_takes(client, settings, django_capture_on_commit_callbacks):
    settings.MAIL_CODES_PER_MINUTE = 10
    emails(10, "sent", 0)
    emails(25, "queued", 2)
    page = register(client, django_capture_on_commit_callbacks)
    assert "Your code is on its way" in page and "about 3 minutes" in page and "new@example.com" in page
    assert "Send a new code" not in page and "We sent a code" not in page  # asking again only makes the line longer
    assert not mail.outbox
    OutboxEmail.objects.filter(status="queued").exclude(to_email="new@example.com").delete()
    OutboxEmail.objects.filter(status="sent").delete()
    send_pending()
    page = client.get(reverse(CODE_PAGE)).content.decode()
    assert "We sent a code to" in page and "Send a new code" in page


def test_the_days_emails_are_used_up(client, settings, make_person, django_capture_on_commit_callbacks):
    settings.MAIL_DAILY_CAP = 5
    emails(5, "sent", 60)
    page = register(client, django_capture_on_commit_callbacks)
    assert "No more codes today" in page and 'name="code"' not in page and "We sent a code" not in page
    client.logout()
    make_person(email="old@example.com")
    with django_capture_on_commit_callbacks(execute=True):
        code_page = client.post(reverse("account_reset_password"), {"email": "old@example.com"}).url
    page = client.get(code_page).content.decode()
    assert "No more codes today" in page and 'name="code"' not in page
    assert not mail.outbox


def test_a_new_code_replaces_one_that_is_still_waiting(client, settings, django_capture_on_commit_callbacks):
    settings.MAIL_CODES_PER_MINUTE = 1
    emails(1, "sent", 0)
    register(client, django_capture_on_commit_callbacks)
    cache.clear()  # ten seconds later
    with django_capture_on_commit_callbacks(execute=True):
        client.post(reverse(CODE_PAGE), {"action": "resend"})
    mine = OutboxEmail.objects.filter(to_email="new@example.com").order_by("pk")
    assert [e.status for e in mine] == ["cancelled", "queued"] and "newer email" in mine[0].text_body
    settings.MAIL_CODES_PER_MINUTE = 50
    send_pending()
    assert len(mail.outbox) == 1


def test_asking_for_someone_elses_address_leaves_their_code_in_the_line(settings, client, make_person, django_capture_on_commit_callbacks):
    settings.MAIL_CODES_PER_MINUTE = 1
    emails(1, "sent", 0)
    make_person(email="me@example.com")
    for browser in (client, Client()):
        with django_capture_on_commit_callbacks(execute=True):
            browser.post(reverse("account_reset_password"), {"email": "me@example.com"})
    assert OutboxEmail.objects.filter(to_email="me@example.com", status="queued").count() == 2


def test_a_code_that_failed_once_is_tried_again_soon(client, monkeypatch, django_capture_on_commit_callbacks):
    from django.core.mail import EmailMultiAlternatives

    def down(self, fail_silently=False):
        raise ConnectionError("provider down")

    monkeypatch.setattr(EmailMultiAlternatives, "send", down)
    page = register(client, django_capture_on_commit_callbacks)
    assert "Your code is on its way" in page and "about 2 minutes" in page


def test_admins_are_warned_before_the_days_emails_run_out(client, settings, make_person):
    from django.contrib.auth.models import Group

    settings.MAIL_DAILY_CAP, settings.MAIL_CODE_RESERVE = 10, 3
    admin = make_person(full_name="Admin Only", is_staff=True)
    admin.groups.add(Group.objects.get(name="Admin"))
    client.force_login(admin)
    emails(6, "sent", 60)
    assert "Emails used in 24 hours" not in client.get("/admin/").content.decode()
    emails(1, "sent", 30)
    page = client.get("/admin/").content.decode()
    assert "Emails used in 24 hours" in page and "7 of 10" in page
    emails(3, "sent", 30)
    assert "nobody new can get a code" in client.get(reverse("ops_status")).content.decode()
