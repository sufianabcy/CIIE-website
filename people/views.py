import time

from allauth.account.adapter import get_adapter
from allauth.account.views import RequestLoginCodeView
from allauth.core import ratelimit
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache

from ops.models import SiteSettings

from .finder import find_typed
from .forms import (
    ChangePasswordForm,
    CodeForm,
    NewAccountForm,
    NewPasswordForm,
    ProfileForm,
    SignInForm,
)
from .models import Person
from .navigation import home_for, next_page, with_next
from .services import (
    SignInRefused,
    check_password_signin,
    has_own_password,
    open_account,
)

IN_APP_BROWSERS = ("Instagram", "FBAN", "FBAV", "WhatsApp", "Snapchat", "LinkedInApp", "Line/")
WRONG_PASSWORDS_PER_HOUR = 300  # from one address, which a whole campus can share. One account locks after far fewer.


# --- The sign-in page -----------------------------------------------------------------------------


def _doors(request, password_form=None, code_form=None) -> dict:
    """The sign-in page has two doors: a password opens the first, an emailed code the second. The one someone came for
    is shown first."""
    site = SiteSettings.load()
    google = site.signin_google_enabled and settings.GOOGLE_CLIENT_ID
    in_app = any(marker in request.META.get("HTTP_USER_AGENT", "") for marker in IN_APP_BROWSERS)
    return {
        "password_form": password_form or SignInForm(),
        # What they typed at the first door is there already, for when they forgot the password.
        "code_form": code_form or CodeForm(initial={"email": request.POST.get("login", "")}),
        "code_first": code_form is not None,
        "next": next_page(request),
        "google": google and not in_app,
        "google_blocked": google and in_app,
        "microsoft": site.signin_microsoft_enabled and settings.MICROSOFT_CLIENT_ID and settings.KL_MICROSOFT_TENANT_ID,
    }


def _check_password(request, typed: str, password: str) -> Person:
    """Whose password this is. An address that types very many wrong ones has to wait."""
    wrong_tries = f"wrong-passwords:{get_adapter(request).get_client_ip(request)}:{int(time.time() // 3600)}"
    if cache.get(wrong_tries, 0) >= WRONG_PASSWORDS_PER_HOUR:
        raise SignInRefused("Too many wrong tries from this network. Wait an hour, or get a code to choose a new password.")
    try:
        return check_password_signin(find_typed(typed), password)
    except SignInRefused:
        cache.set(wrong_tries, cache.get(wrong_tries, 0) + 1, 3600)
        raise


@never_cache
def signin(request):
    """The sign-in page, and its first door: a password."""
    next_url = next_page(request)
    if "register" in (request.GET.get("mode"), request.POST.get("mode")):  # the link in older emails
        return redirect(with_next("signin_code", next_url))
    if request.user.is_authenticated:
        return redirect(next_url or home_for(request.user))
    form = SignInForm(request.POST or None)
    if form.is_valid():
        try:
            person = _check_password(request, form.cleaned_data["login"], form.cleaned_data["password"])
        except SignInRefused as why:
            form.add_error(None, str(why))
        else:
            login(request, person, backend="django.contrib.auth.backends.ModelBackend")
            return redirect(next_url or home_for(person))
    return render(request, "people/signin.html", _doors(request, password_form=form))


@method_decorator(never_cache, name="dispatch")
class CodeDoor(RequestLoginCodeView):
    """The second door: an emailed code, for someone new and for a forgotten password. The code opens the account that
    the email belongs to, and a password comes next (see PasswordChangeRequiredMiddleware)."""

    form_class = CodeForm
    template_name = "people/signin.html"

    def get_initial(self):
        old_code = "old_code" in self.request.GET  # theirs has stopped working, so the email is there for a new one
        return {"email": self.request.session.get("code_to", "") if old_code else ""}

    def _redirect_to_pending_stage(self, request, stage):
        return None  # whoever comes back here wants a new code, not the page that waits for the last one

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        return context | _doors(self.request, code_form=context["form"]) | {"old_code": "old_code" in self.request.GET}

    def form_valid(self, form):
        email = form.cleaned_data["email"]
        if not ratelimit.consume(self.request, action="request_login_code", key=email):
            form.add_error("email", "That was a lot of codes. Wait a few minutes, then try again.")
            return self.form_invalid(form)
        self.request.session["code_to"] = email
        form._user = open_account(email)
        return super().form_valid(form)


# --- Passwords ------------------------------------------------------------------------------------


@never_cache
@login_required
def password_change(request):
    """Choose a password: the last page after an emailed code, in place of a temporary one, or any time."""
    person, next_url = request.user, next_page(request)
    by_code = request.session.get("came_by_code", False)
    if has_own_password(person) and not by_code:
        form_class, title = ChangePasswordForm, "Change your password"
    elif by_code and not person.full_name:
        form_class, title = NewAccountForm, "Tell us who you are"
    else:
        form_class, title = NewPasswordForm, "Choose a new password" if person.has_usable_password() else "Choose a password"
    form = form_class(person, request.POST or None)
    if form.is_valid():
        form.save()
        update_session_auth_hash(request, person)
        request.session.pop("came_by_code", None)
        messages.success(request, form.saved)
        if form.cleaned_data.get("role") == Person.Kind.FACULTY:
            return redirect(with_next("faculty_register", next_url))
        return redirect(next_url or home_for(person))
    return render(request, "people/password_change.html", {
        "form": form, "title": title, "by_code": by_code, "temporary": person.must_change_password and not by_code, "next": next_url,
    })


# --- Details --------------------------------------------------------------------------------------


@login_required
def profile(request):
    """Their details. Someone new gives them when they join their first event (see profile_required)."""
    person, next_url = request.user, next_page(request)
    form = ProfileForm(request.POST or None, instance=person)
    if form.is_valid():
        form.save()
        messages.success(request, "Your details are saved.")
        return redirect(next_url or "profile")
    return render(request, "people/profile.html", {"form": form, "next": next_url, "first_time": not person.profile_complete})
