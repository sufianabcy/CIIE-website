"""Where someone goes next: back to the page they came for, or to the page they work from."""

from urllib.parse import urlencode

from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme


def next_page(request) -> str:
    """The page they were on their way to, if it is one of ours."""
    url = request.POST.get("next") or request.GET.get("next") or ""
    ours = url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    return url if ours else ""


def with_next(name: str, next_url: str) -> str:
    """The address of a page that they leave for next_url."""
    url = reverse(name)
    return f"{url}?{urlencode({'next': next_url})}" if next_url and next_url != url else url


def home_for(person) -> str:
    """The page someone works from: judging and helping, running events, or their own events."""
    if person.must_change_password:
        return reverse("password_change")
    if person.faculty_roles.exists() or person.supervisor_roles.exists() or person.volunteer_roles.exists():
        return reverse("staff_home")
    if person.is_coordinator or person.door_events.door_open().exists():
        return reverse("manage")
    return reverse("my_registrations")
