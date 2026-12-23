"""Accounts: which one a password or an emailed code opens, and which email its owner signs in with.

people/finder.py says who someone is. An address that is only written down for someone can say who a row of a sheet is
about, but only an address that is really theirs may open their account: that is decided here, for every page that sends
a code.
"""

import logging

from allauth.account.models import EmailAddress
from django.utils import timezone

from .finder import listed_with, owner_of, taken_by
from .models import Person, is_kl_email, normalise_email, student_id_from_kl_email

log = logging.getLogger(__name__)


def has_own_password(person: Person) -> bool:
    """They chose a password themselves (not a temporary one from the organisers)."""
    return person.has_usable_password() and not person.must_change_password


# --- Which account a code opens -------------------------------------------------------------------


class CannotOpen(Exception):
    """Why a code to this address opens no account, in words for the person."""


def _signs_in_with(person, email) -> bool:
    return email in (person.email, person.kl_email) or EmailAddress.objects.filter(user=person, email=email, verified=True).exists()


def _in_use(person) -> bool:
    return has_own_password(person) or EmailAddress.objects.filter(user=person, verified=True).exists()


def account_to_open(email: str) -> Person:
    """The account that a code sent to this address opens.

    The KL email of a KL ID an organiser typed opens that account too, but only while nobody uses it yet: a mistyped ID
    must never let one student in to another's account.
    """
    person = owner_of(email)
    if person is None and listed_with(email):
        raise CannotOpen("This email is saved for you, but you sign in with a different one. For KL students it is the KL email.")
    if person is None:
        raise CannotOpen("No account has this email. New here? Choose New registration.")
    if not person.is_active:
        raise CannotOpen("This account is switched off. Please ask the organisers.")
    if not _signs_in_with(person, email) and _in_use(person):
        raise CannotOpen("Your KL ID is on an account that signs in with another email. Use that email, or ask the organisers.")
    return person


# --- Which email they sign in with ----------------------------------------------------------------


def keep_main_email(person: Person) -> None:
    """Note that their sign-in email is the main one. allauth isn't told about emails that organisers type, and would
    quietly make the next address someone adds their sign-in email instead."""
    if person.email and not EmailAddress.objects.filter(user=person, primary=True).exists():
        EmailAddress.objects.update_or_create(user=person, email=person.email, defaults={"primary": True})


def expect_code(person: Person, email: str) -> None:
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


def forget_unproved(email: str) -> None:
    """Drop notes of an address that is nobody's: a code nobody used, or a mistyped email since corrected."""
    if owner_of(email) is None:
        EmailAddress.objects.filter(email=email, verified=False).delete()
