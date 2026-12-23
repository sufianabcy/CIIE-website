"""Accounts: which one a password or an emailed code opens, which email its owner signs in with, their password, and
whether they are faculty.

people/finder.py says who someone is. An address that is only written down for someone can say who a row of a sheet is
about, but only an address that is really theirs may open their account: that is decided here, for every page that sends
a code.
"""

import logging
import secrets

from allauth.account.models import EmailAddress
from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.utils import timezone

from ops.models import SiteSettings

from .finder import listed_with, owner_of, taken_by
from .models import Person, is_kl_email, normalise_email, student_id_from_kl_email

log = logging.getLogger(__name__)

# --- Passwords ------------------------------------------------------------------------------------

# No 0/O, 1/I/L or U, so a password copied from a printout or a phone works first time.
ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
MAX_FAILED_SIGNINS = 8


def _random(n: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def has_own_password(person: Person) -> bool:
    """They chose a password themselves (not a temporary one from the organisers)."""
    return person.has_usable_password() and not person.must_change_password


def issue_temp_password(person: Person, expires_at) -> str:
    """Give a new temporary password, and a login ID if they have none, for people without an email. Returns the
    password, which is never stored."""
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


def save_password(person: Person, password: str) -> None:
    """A password they chose themselves. It takes the place of a temporary one, and lifts the lock of too many wrong tries."""
    person.set_password(password)
    person.must_change_password = False
    person.temp_password_expires_at = None
    person.failed_password_signins = 0
    person.save()


class SignInRefused(Exception):
    """Why a password doesn't sign them in, in words for the person."""


def check_password_signin(person: Person | None, password: str) -> Person:
    """The person, if this password signs them in now; otherwise SignInRefused. Too many wrong tries lock the account
    until they choose a new password by emailed code."""
    wrong = "These don't match. Try again, or get a code to choose a new password."
    if person is None or not person.is_active or not person.has_usable_password():
        raise SignInRefused(wrong)
    if person.failed_password_signins >= MAX_FAILED_SIGNINS:
        raise SignInRefused("Too many wrong passwords. Get a code to choose a new one, or ask the organisers.")
    if not person.check_password(password or ""):
        Person.objects.filter(pk=person.pk).update(failed_password_signins=person.failed_password_signins + 1)
        raise SignInRefused(wrong)
    if person.must_change_password and person.temp_password_expires_at and timezone.now() > person.temp_password_expires_at:
        raise SignInRefused("This temporary password has expired. Get a code to choose your own, or ask the organisers for a new one.")
    Person.objects.filter(pk=person.pk).update(failed_password_signins=0)
    return person


# --- Which account a code opens -------------------------------------------------------------------


class CannotOpen(Exception):
    """Why no code goes to this address, in words for the person."""


class OnlyWrittenDown(CannotOpen):
    """The address is written down for someone who signs in with a different one, and that may be who is asking."""


def _signs_in_with(person, email) -> bool:
    return email in (person.email, person.kl_email) or EmailAddress.objects.filter(user=person, email=email, verified=True).exists()


def _in_use(person) -> bool:
    return has_own_password(person) or EmailAddress.objects.filter(user=person, verified=True).exists()


def account_to_open(email: str, not_them: bool = False) -> Person | None:
    """The account that a code sent to this address opens, or None when that makes a new one.

    The KL email of a KL ID an organiser typed opens that account too, but only while nobody uses it yet: a mistyped ID
    must never let one student in to another's account. not_them: they say that they are not the person this address is
    written down for.
    """
    person = owner_of(email)
    if person is None:
        if listed_with(email) and not not_them:
            raise OnlyWrittenDown("This email is saved for someone who signs in with a different one. If that is you, type your "
                                  "KL ID or KL email here: your team, room and events are already there.")
        if not SiteSettings.load().signin_email_code_enabled:
            raise CannotOpen("New accounts are paused for a few minutes. Please try again soon.")
        return None
    if not person.is_active:
        raise CannotOpen("This account is switched off. Please ask the organisers.")
    if not _signs_in_with(person, email) and _in_use(person):
        raise CannotOpen("Your KL ID is on an account that signs in with another email. Use that email, or ask the organisers.")
    return person


def open_account(email: str) -> Person:
    """The account that a code to this address opens, made now if it is a new one."""
    person = account_to_open(email, not_them=True)
    if person is None:
        _forget_unproved(email)
        try:
            with transaction.atomic():
                person = Person.objects.create_user(email=email, must_change_password=True)
        except IntegrityError:  # the button was pressed twice
            person = account_to_open(email)
    _expect_code(person, email)
    return person


# --- Which email they sign in with ----------------------------------------------------------------


def keep_main_email(person: Person) -> None:
    """Note that their sign-in email is the main one. allauth isn't told about emails that organisers type, and would
    quietly make the next address someone adds their sign-in email instead."""
    if person.email and not EmailAddress.objects.filter(user=person, primary=True).exists():
        EmailAddress.objects.update_or_create(user=person, email=person.email, defaults={"primary": True})


def _expect_code(person: Person, email: str) -> None:
    """Note that this address is theirs to prove. Without the note, allauth forgets that the code proved it, and asks for
    a second code."""
    keep_main_email(person)
    EmailAddress.objects.get_or_create(user=person, email=email)


def use_proved_email(address: EmailAddress) -> None:
    """Until someone uses their account, its email is only what an organiser typed. The first address they prove with a
    code becomes the one they sign in with, and the typed one stays as a contact address."""
    person = address.user
    typed = EmailAddress.objects.filter(user=person, primary=True, verified=False).first()
    if typed is None or has_own_password(person):
        return
    typed.delete()
    address.set_as_primary()
    if not person.contact_email:
        person.contact_email = typed.email
        person.save(update_fields=["contact_email"])


def mark_kl_verified(person: Person, kl_email: str) -> None:
    """They proved that they own this KL address, so they count as KL, and a student's KL ID is known from it.

    When a different account has that address or its KL ID, nothing changes: two accounts of one student are for an admin
    to sort out, and must not stop a sign-in.
    """
    kl_email = normalise_email(kl_email)
    if not is_kl_email(kl_email):
        return
    if other := taken_by("kl_email", kl_email, besides=person):
        log.warning("Person %s proved a KL email that belongs to person %s", person.pk, other.pk)
        return
    person.kl_email = kl_email
    person.student_id = person.student_id or student_id_from_kl_email(kl_email)
    person.kl_verified_at = person.kl_verified_at or timezone.now()
    person.save(update_fields=["kl_email", "student_id", "kl_verified_at"])


def _forget_unproved(email: str) -> None:
    """Drop notes of an address that is nobody's: a code nobody used, or a mistyped email since corrected."""
    if owner_of(email) is None:
        EmailAddress.objects.filter(email=email, verified=False).delete()


# --- Student or faculty ---------------------------------------------------------------------------


def make_faculty(person: Person) -> None:
    if person.kind != Person.Kind.FACULTY:
        person.kind = Person.Kind.FACULTY
        person.save(update_fields=["kind"])
    person.groups.add(Group.objects.get_or_create(name="Faculty")[0])
