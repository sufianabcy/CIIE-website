import segno
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.parts import RUN_EVENT
from access.rules import Rights, is_admin, may_start_events
from access.selectors import event_for, events_where
from registrations.answers import unanswered
from registrations.models import Registration
from registrations.selectors import coming_up, signup_state, why_they_stay
from results.selectors import prizes
from teams.selectors import problems_are_out, problems_of, rules_of

from .models import Event
from .selectors import missing_in_report, report_numbers, with_counts
from .services import set_signup

PAST_SHOWN = 10  # on Run events, before someone asks for all of them


def home(request):
    """The landing page: what KL-CIIE events are, the next few events, and how to join."""
    upcoming = list(Event.objects.public().upcoming()[:6])
    events_url = request.build_absolute_uri(reverse("event_list"))
    # A real, scannable QR on the hero pass: it opens the event list.
    hero_qr = segno.make_qr(events_url, error="m").svg_inline(scale=4, border=0, omitsize=True)
    places = Registration.objects.with_a_place().filter(event__is_practice=False)
    return render(
        request,
        "events/home.html",
        {
            "upcoming": upcoming,
            "next_event": upcoming[0] if upcoming else None,
            "upcoming_count": Event.objects.public().upcoming().count(),
            "events_run": Event.objects.public().completed().count(),
            "registered_total": places.count(),
            "came_total": places.who_came().count(),
            "hero_qr": hero_qr,
        },
    )


def event_list(request):
    tab = request.GET.get("tab", "upcoming")
    query = request.GET.get("q", "").strip()
    events = Event.objects.public()
    events = events.completed() if tab == "completed" else events.upcoming()
    if query:
        events = events.filter(Q(title__icontains=query) | Q(summary__icontains=query) | Q(venue__icontains=query))
    mine = coming_up(request.user)[:4] if request.user.is_authenticated else []
    return render(request, "events/list.html", {"events": events[:60], "tab": tab, "q": query, "my_events": mine})


def event_detail(request, slug):
    event = get_object_or_404(Event, slug=slug)
    can = Rights(request.user, event)
    if (event.is_draft or event.is_practice) and not can.can(RUN_EVENT):
        raise Http404
    open_now, closed_reason = signup_state(event)
    registration = None
    if request.user.is_authenticated:
        registration = Registration.objects.filter(event=event, person=request.user, status=Registration.Status.CONFIRMED).first()
    questions = list(event.questions_asked()) if registration else []
    return render(
        request,
        "events/detail.html",
        {
            "event": event,
            "registration": registration,
            "can_cancel": registration is not None and not why_they_stay(registration),
            "questions": questions,
            "unanswered": unanswered(registration, questions),
            "open_now": open_now,
            "closed_reason": closed_reason,
            "can": can,
            "prizes": prizes(event, only_shown=True),
            "team_rules": rules_of(event) if event.has("teams") else None,
            "problems": problems_of(event) if event.has("problems") and problems_are_out(event) else [],
        },
    )


@never_cache
@login_required
def manage(request):
    """The events someone runs: for an admin first the ones that wait for a yes, then what comes next, then the past. Everyone
    who runs none, and may not start one, has what they do at events on My events."""
    events = list(with_counts(events_where(request.user)).select_related("kind").order_by("starts_at", "title", "pk"))
    if not events and not may_start_events(request.user):
        return redirect("my_events")
    waiting, ahead, past = [], [], []
    for event in events:
        behind = event.is_over or event.status == Event.Status.CANCELLED
        (waiting if event.asked_at and is_admin(request.user) else past if behind else ahead).append(event)
    past.reverse()
    shown = past if request.GET.get("past") == "all" else past[:PAST_SHOWN]
    return render(request, "events/manage.html", {
        "groups": [("Waiting for your yes", waiting), ("Now and next", ahead), ("Past and cancelled", shown)], "waiting": waiting,
        "has_events": bool(events), "all_past": len(past) if len(shown) < len(past) else 0,
    })


@login_required
def report(request, slug):
    event = event_for(request.user, slug, "edit_event")
    numbers = report_numbers(event)
    return render(
        request,
        "events/report.html",
        {"event": event, "numbers": numbers, "missing": missing_in_report(event, numbers), "prizes": prizes(event, only_shown=True)},
    )


@login_required
@require_POST
def toggle_registration(request, slug):
    """One-click "Open for registration" switch, for everyone who runs the event."""
    event, is_open = event_for(request.user, slug, block="signup"), request.POST.get("open") == "1"
    set_signup(event, is_open)
    messages.success(request, "People can sign up on the website." if is_open else "Sign-up is closed. The organisers can still add people.")
    target = request.POST.get("next", "")
    return redirect(target) if target.startswith("/") and not target.startswith("//") else redirect("event_home", slug)
