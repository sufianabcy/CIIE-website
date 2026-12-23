from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from events.models import Event
from hackathon.models import FacultyRequest
from mailer.models import OutboxEmail

HOME = "/admin/"


def test_dashboard_counts_what_needs_attention(client, admin_user, make_person, make_event):
    applicant = make_person()
    FacultyRequest.objects.create(person=applicant, full_name="A", employee_id="E1", department="CSE", designation="AP", phone="9000000000")
    OutboxEmail.objects.create(to_email="a@example.com", subject="x", text_body="x", status=OutboxEmail.Status.FAILED)
    OutboxEmail.objects.create(to_email="b@example.com", subject="x", text_body="x", created_at=timezone.now() - timedelta(hours=1))
    OutboxEmail.objects.create(to_email="c@example.com", subject="x", text_body="x")  # just queued: not stuck
    make_event(title="This week", starts_at=timezone.now() + timedelta(days=2), ends_at=timezone.now() + timedelta(days=2, hours=3))
    make_event(title="Later", starts_at=timezone.now() + timedelta(days=30), ends_at=timezone.now() + timedelta(days=30, hours=3))
    make_event(title="Asked", kind="pitching", status=Event.Status.DRAFT, asked_at=timezone.now(),
               starts_at=timezone.now() + timedelta(days=40), ends_at=timezone.now() + timedelta(days=40, hours=3))
    client.force_login(admin_user)
    response = client.get(HOME)
    attention = {a["label"]: a["value"] for a in response.context["attention"]}
    assert attention == {"Events waiting for your yes": 1, "Faculty requests waiting": 1, "Emails failed or stuck": 2, "Last good backup": "never",
                         "Events this week": 1}
    body = response.content.decode()
    assert "+ New event" in body and "Create a hackathon" in body and "Find a person" in body and "SQL console" in body
    assert "This week" in body and "Later" in body and "Asked" in body and "Waiting for a yes" in body


def test_empty_home_says_what_to_do_first(client, admin_user):
    client.force_login(admin_user)
    body = client.get(HOME).content.decode()
    assert "No events yet." in body and f'href="{reverse("event_new")}"' in body


def test_events_are_run_on_the_website_and_the_admin_leads_there(client, admin_user, organiser, event):
    for person, pages in ((admin_user, ("manage", "event_kinds", "event_starters")), (organiser, ("manage",))):
        client.force_login(person)
        body = client.get(HOME).content.decode()
        assert reverse("event_home", args=[event.slug]) in body
        for name in ("manage", "event_kinds", "event_starters"):
            assert (f'href="{reverse(name)}"' in body) == (name in pages), (person, name)


def test_technical_tables_are_for_superusers_only(client, admin_user, superuser):
    client.force_login(admin_user)
    body = client.get(HOME).content.decode()
    assert "Change history" not in body and "Verified email addresses" not in body and "Advanced" not in body
    assert client.get("/admin/pghistory/events/").status_code == 403
    assert client.get("/admin/account/emailaddress/").status_code == 403
    client.force_login(superuser)
    body = client.get(HOME).content.decode()
    assert "Advanced" in body and "Verified email addresses" in body and "Change history" in body
    assert client.get("/admin/account/emailaddress/").status_code == 200


def test_organisers_see_their_events_without_admin_counts(client, organiser, event):
    client.force_login(organiser)
    response = client.get(HOME)
    assert response.context["attention"] == [] and not response.context["can_add_event"]
    assert event.title.encode() in response.content
