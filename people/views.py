import time
from urllib.parse import urlencode

from allauth.account.adapter import get_adapter
from allauth.account.models import EmailAddress
from allauth.account.views import RequestLoginCodeView
from allauth.core import ratelimit
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache

from ops.models import SiteSettings

from .finder import find_typed
from .forms import (
    ChangePasswordForm,
    CodeForm,
    NewPasswordForm,
    ProfileForm,
    SignInForm,
)
from .models import Person, is_kl_email
from .services import (
    SignInRefused,
    check_password_signin,
    has_own_password,
    open_account,
    save_password,
)

IN_APP_BROWSERS = ("Instagram", "FBAN", "FBAV", "WhatsApp", "Snapchat", "LinkedInApp", "Line/")
WRONG_PASSWORDS_PER_HOUR = 300  # from one address, which a whole campus can share. One account locks after far fewer.


# --- Where someone goes next ----------------------------------------------------------------------


def _next(request) -> str:
    """The page they were on their way to, if it is one of ours."""
    url = request.POST.get("next") or request.GET.get("next") or ""
    ours = url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    return url if ours else ""


def _with_next(name: str, next_url: str) -> str:
    url = reverse(name)
    return f"{url}?{urlencode({'next': next_url})}" if next_url and next_url != url else url


def _staff_landing(person) -> str:
    """The page someone works from: judging and helping, running events, or their own events."""
    if person.must_change_password:
        return "password_change"
    if person.faculty_roles.exists() or person.supervisor_roles.exists() or person.volunteer_roles.exists():
        return "staff_home"
    if person.is_coordinator or person.door_events.door_open().exists():
        return "manage"
    return "my_registrations"


def _onward(person, next_url: str):
    """Where to go once signed in with a password of their own. Faculty and hackathon helpers go straight to their
    pages (their details come from the organisers); others fill in their profile first, once."""
    landing = _staff_landing(person)
    if not person.profile_complete and landing != "staff_home":
        return redirect(_with_next("profile", next_url))
    return redirect(next_url or landing)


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
        "next": _next(request),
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
    next_url = _next(request)
    if "register" in (request.GET.get("mode"), request.POST.get("mode")):  # the link in older emails
        return redirect(_with_next("signin_code", next_url))
    if request.user.is_authenticated:
        return redirect(next_url or _staff_landing(request.user))
    form = SignInForm(request.POST or None)
    if form.is_valid():
        try:
            person = _check_password(request, form.cleaned_data["login"], form.cleaned_data["password"])
        except SignInRefused as why:
            form.add_error(None, str(why))
        else:
            login(request, person, backend="django.contrib.auth.backends.ModelBackend")
            if person.must_change_password:
                return redirect(_with_next("password_change", next_url))
            return _onward(person, next_url)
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
    """Choose a password: after an emailed code, in place of a temporary one, or any time."""
    person, next_url = request.user, _next(request)
    by_code = request.session.get("came_by_code", False)
    knows_theirs = has_own_password(person) and not by_code
    form = (ChangePasswordForm if knows_theirs else NewPasswordForm)(person, request.POST or None)
    if form.is_valid():
        save_password(person, form.cleaned_data["password"])
        update_session_auth_hash(request, person)
        request.session.pop("came_by_code", None)
        messages.success(request, "Password saved. Use it next time you sign in.")
        return _onward(person, next_url)
    return render(request, "people/password_change.html", {
        "form": form, "by_code": by_code, "temporary": person.must_change_password and not by_code,
        "knows_theirs": knows_theirs, "next": next_url,
    })


# --- Details --------------------------------------------------------------------------------------


@login_required
def profile(request):
    """Your details. The first time after a new registration: "Are you a student or faculty?", then only those details."""
    person = request.user
    next_url = _next(request)
    first_time = not person.profile_complete
    choosing = (
        first_time and person.source == Person.Source.SIGNUP and person.kind == Person.Kind.STUDENT
        and not person.is_faculty and not person.faculty_requests.exists()
    )
    chosen = request.POST.get("as") or request.GET.get("as")
    if choosing and chosen not in ("student", "faculty"):
        return render(request, "people/choose_type.html", {"next": next_url})
    if choosing and chosen == "faculty":
        return _faculty_registration(request, person, next_url)
    form = ProfileForm(request.POST or None, instance=person)
    if request.method == "POST" and form.is_valid():
        person = form.save(commit=False)
        if not person.profile_completed_at:
            person.profile_completed_at = timezone.now()
        person.save()
        messages.success(request, "Profile saved.")
        return redirect(next_url or _staff_landing(person))
    verified_emails = EmailAddress.objects.filter(user=person, verified=True)
    return render(
        request,
        "people/profile.html",
        {
            "form": form,
            "next": next_url,
            "first_time": first_time,
            "choosing": choosing,
            "kl_domains": settings.KL_EMAIL_DOMAINS,
            "has_kl_email": any(is_kl_email(a.email) for a in verified_emails),
        },
    )


def _faculty_registration(request, person, next_url):
    """Faculty details at registration. The account stays a student account until an admin approves the request."""
    from hackathon import services as hackathon_services
    from hackathon.forms import FacultyRequestForm

    form = FacultyRequestForm(request.POST or None, initial={"full_name": person.full_name, "phone": person.phone,
                                                             "department": person.branch})
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic():
                person.full_name = " ".join(data["full_name"].split())
                person.phone = data["phone"]
                person.branch = data["department"]
                person.designation = data["designation"]
                person.profile_completed_at = timezone.now()
                person.save()
                hackathon_services.request_faculty(person, data)
        except (hackathon_services.RequestError, IntegrityError):
            messages.info(request, "Your faculty request is already waiting for an admin.")
        else:
            messages.success(request, "Registered. An admin checks every faculty request; you'll get an email when they decide.")
        return redirect(next_url or "faculty_register")
    return render(request, "people/profile.html", {
        "form": form, "next": next_url, "first_time": True, "choosing": True, "as_faculty": True,
        "kl_domains": settings.KL_EMAIL_DOMAINS,
    })
