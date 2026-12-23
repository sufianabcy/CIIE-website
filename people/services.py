"""Accounts: which email their owner signs in with."""

from allauth.account.models import EmailAddress

from .models import Person


def keep_main_email(person: Person) -> None:
    """Note that their sign-in email is the main one. allauth isn't told about emails that organisers type, and would
    quietly make the next address someone adds their sign-in email instead."""
    if person.email and not EmailAddress.objects.filter(user=person, primary=True).exists():
        EmailAddress.objects.update_or_create(user=person, email=person.email, defaults={"primary": True})
