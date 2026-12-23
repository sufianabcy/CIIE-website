"""Where someone goes next: back to the page they came for, or to the page everyone starts on."""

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
    return f"{url}?{urlencode({'next': next_url}, safe='/')}" if next_url and next_url != url else url


def home_for(person) -> str:
    """The page someone starts on: My events, with what their jobs ask of them at the top."""
    return reverse("password_change" if person.must_change_password else "my_events")
