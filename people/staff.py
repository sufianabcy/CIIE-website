"""Password sign-in: temporary passwords from the organisers, and lockout after wrong tries.

Everyone signs in with a password. People who were imported may have no usable email,
so a temporary password comes with a short login ID as well.
"""

import secrets

from django.utils import timezone

from .finder import taken_by
from .models import Person

# No 0/O, 1/I/L or U, so a password copied from a printout or a phone works first time.
ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
MAX_FAILED_SIGNINS = 8


def _random(n: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def issue_temp_password(person: Person, expires_at) -> str:
    """Give a new temporary password (and a login ID if they have none). Returns the password, never stored."""
    if not person.login_id:
        person.login_id = "S" + _random(6)
        while taken_by("login_id", person.login_id, besides=person):
            person.login_id = "S" + _random(6)
    raw = f"{_random(4)}-{_random(4)}-{_random(4)}"
    person.set_password(raw)
    person.must_change_password = True
    person.temp_password_expires_at = expires_at
    person.failed_password_signins = 0
    person.save()
    return raw


class SignInRefused(Exception):
    pass


def check_password_signin(person: Person | None, password: str) -> Person:
    """The person, if this password signs them in now; otherwise SignInRefused with a reason to show."""
    wrong = "That login and password don't match."
    if person is None or not person.is_active or not person.has_usable_password():
        raise SignInRefused(wrong)
    if person.failed_password_signins >= MAX_FAILED_SIGNINS:
        raise SignInRefused("Too many wrong passwords. Use \"Forgot password\" to set a new one by email code, or ask the organisers.")
    if not person.check_password(password or ""):
        Person.objects.filter(pk=person.pk).update(failed_password_signins=person.failed_password_signins + 1)
        raise SignInRefused(wrong)
    if person.must_change_password and person.temp_password_expires_at and timezone.now() > person.temp_password_expires_at:
        raise SignInRefused("This temporary password has expired. Use \"Forgot password\" to set your own by email code, or ask the organisers for a new one.")
    Person.objects.filter(pk=person.pk).update(failed_password_signins=0)
    return person
