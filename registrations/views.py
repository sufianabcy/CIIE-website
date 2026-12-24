import segno
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.rules import can
from attendance.selectors import noted_about
from events.models import Event
from people.decorators import profile_required
from teams.forms import SignUpTeamForm
from teams.selectors import locked_reason
from teams.services import TeamError, drop_if_empty
from teams.signup import register_team

from .answers import answers_of, unanswered
from .forms import RegistrationForm
from .models import Registration
from .notify import notify_signed_up
from .selectors import signup_state, why_they_stay
from .services import RegistrationError, cancel, register, save_answers


def _welcome(registration) -> str:
    """What someone reads right after signing up."""
    event = registration.event
    if event.has("teams") and registration.is_in_a_team:
        mates = registration.team_membership.team.members.count() > 1
        told = " Teammates who had no place yet have one now, and an email." if mates else ""
        later = "Your room and the times" if event.has("rooms") else "The times of the rounds"
        return f"Your team is in.{told} {later} will show here."
    if event.has("teams"):
        return "You have a place. " + ("The organisers put people in teams." if locked_reason(event) else
                                       "You can start a team here, or a leader can add you to theirs.")
    return "You have a place. This is your pass: show it at the door." if event.has("pass") else "You have a place. See you there."


@never_cache
@profile_required
def register_view(request, slug):
    """Someone signs up: the questions of the event and, where people come in teams, their team."""
    event = get_object_or_404(Event, slug=slug, status=Event.Status.PUBLISHED)
    person = request.user
    existing = Registration.objects.filter(event=event, person=person, status=Registration.Status.CONFIRMED).first()
    if existing:
        return redirect(existing.get_home_url())
    is_open, why_closed = signup_state(event)
    needs_kl = event.kl_only and not person.is_kl_verified
    form = RegistrationForm(request.POST or None, questions=event.questions_asked())
    no_teams = locked_reason(event) if event.has("teams") else ""  # they sign up, and the organisers put them in a team
    team = SignUpTeamForm(request.POST or None, event=event) if event.has("teams") and not no_teams else None
    if request.method == "POST" and is_open and not needs_kl and all([form.is_valid(), team is None or team.is_valid()]):
        try:
            if team is None or team.alone:
                registration, _ = register(event=event, person=person, answers=form.answers())
            else:
                registration = register_team(event, person, team.cleaned_data["name"], team.teammates, form.answers())
        except TeamError as exc:
            team.show(exc)
        except RegistrationError as exc:
            messages.error(request, str(exc))
            return redirect(event)
        else:
            notify_signed_up(registration)
            messages.success(request, _welcome(registration))
            return redirect(registration.get_home_url())
    return render(request, "registrations/register.html", {
        "event": event, "form": form, "team": team, "no_teams": no_teams, "open_now": is_open, "closed_reason": why_closed,
        "needs_kl": needs_kl,
    })


@never_cache
@login_required
def answers_view(request, slug):
    """What someone answered at sign-up. They can change it until the event starts, and answer what a leader or an organiser
    who added them could not answer for them."""
    registration = get_object_or_404(
        Registration.objects.select_related("event__kind"), event__slug=slug, person=request.user, status=Registration.Status.CONFIRMED,
        event__status=Event.Status.PUBLISHED,
    )
    event = registration.event
    questions = list(event.questions_asked())
    if not questions:
        return redirect(registration.get_home_url())
    can_change = event.starts_at > timezone.now()
    form = RegistrationForm(request.POST or None, questions=questions, answers=registration.answers)
    if request.method == "POST" and can_change and form.is_valid():
        save_answers(registration, form.answers(), asked=[question.key for question in questions])
        messages.success(request, "Your answers are saved.")
        return redirect(registration.get_home_url())
    return render(request, "registrations/answers.html", {
        "event": event, "registration": registration, "form": form, "can_change": can_change, "answers": answers_of(registration, questions),
        "missing": unanswered(registration, questions),
    })


def _owned_registration(request, code) -> Registration:
    registration = get_object_or_404(Registration.objects.select_related("event", "person"), pass_code=code)
    user = request.user
    if not user.is_authenticated:
        raise Http404
    if registration.person_id != user.pk and not can(user, "take_attendance", registration.event):
        raise Http404
    return registration


@login_required
def pass_view(request, code):
    registration = _owned_registration(request, code)
    if not registration.event.has("pass"):
        if registration.person_id != request.user.pk:
            raise Http404
        return redirect(registration.get_home_url())
    # The QR holds only the random pass code, so nothing breaks when keys change.
    qr_svg = segno.make_qr(registration.pass_code, error="m").svg_inline(scale=8, border=4, omitsize=True)
    can_cancel = registration.person_id == request.user.pk and registration.is_confirmed and not why_they_stay(registration)
    return render(
        request,
        "registrations/pass.html",
        {"registration": registration, "event": registration.event, "qr_svg": qr_svg, "can_cancel": can_cancel, "noted": noted_about(registration)},
    )


@login_required
@require_POST
def cancel_view(request, code):
    """Someone cancels their own place. A team that was only them goes with it."""
    registration = _owned_registration(request, code)
    if registration.person_id != request.user.pk:
        raise Http404
    try:
        if reason := why_they_stay(registration):
            raise RegistrationError(reason)
        team = cancel(registration, by=request.user)
    except RegistrationError as exc:
        messages.error(request, str(exc))
    else:
        if team:
            drop_if_empty(team)
        messages.success(request, f"You gave your place at {registration.event.title} back.")
    return redirect("my_events")
