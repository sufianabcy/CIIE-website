"""Where someone goes next: back to the page they came for, or to the page they work from."""

from urllib.parse import urlencode

from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from access.selectors import Work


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
    """The page someone works from: judging and volunteering at hackathons, running events, or their own events."""
    if person.must_change_password:
        return reverse("password_change")
    work = Work(person)
    if work.judges or work.has_hackathon_rooms:
        return reverse("staff_home")
    if work.runs_events:
        return reverse("manage")
    return reverse("my_registrations")
