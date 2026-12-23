"""Keep KL status, and whether someone still has to choose a password, in step with what the person has done."""

from allauth.account.models import EmailAddress
from allauth.account.signals import authentication_step_completed, email_confirmed, user_logged_in
from allauth.socialaccount.models import SocialAccount
from django.conf import settings
from django.dispatch import receiver

from .models import is_kl_email
from .services import mark_kl_verified, use_proved_email


def refresh_kl_status(person) -> None:
    if person.is_kl_verified:
        return
    for address in EmailAddress.objects.filter(user=person, verified=True):
        if is_kl_email(address.email):
            mark_kl_verified(person, address.email)
            return
    # A Microsoft sign-in counts only when it came from KL's own tenant.
    tenant = settings.KL_MICROSOFT_TENANT_ID
    if tenant:
        for account in SocialAccount.objects.filter(user=person, provider="microsoft"):
            data = account.extra_data or {}
            email = data.get("mail") or data.get("userPrincipalName")
            if data.get("tid") == tenant and is_kl_email(email):
                mark_kl_verified(person, email)
                return


@receiver(email_confirmed)
def on_email_confirmed(request, email_address, **kwargs):
    use_proved_email(email_address)
    refresh_kl_status(email_address.user)


@receiver(user_logged_in)
def on_logged_in(request, user, **kwargs):
    refresh_kl_status(user)


@receiver(authentication_step_completed)
def on_code_typed(request, method, **kwargs):
    """A code shows that the email is theirs. What comes next is a password: a first one, or a new one for one they forgot."""
    if method == "code":
        request.session["came_by_code"] = True
