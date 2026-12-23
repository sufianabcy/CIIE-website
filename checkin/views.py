from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from access.models import EventJob
from access.parts import RUN_EVENT
from access.rules import can
from access.selectors import event_for
from access.services import give_job
from events.models import Event
from events.selectors import places
from registrations.models import Registration

from . import selectors, services
from .forms import UndoForm, WalkInForm
from .models import CheckIn, ScanLog


def _door_event(request, slug, action="take_attendance") -> Event:
    """An event with one list of names, for someone who may do this there."""
    event = event_for(request.user, slug, action, "names")
    if not event.has_one_list:
        raise Http404
    return event


def _gate(request) -> str:
    gate = (request.POST.get("gate") or request.GET.get("gate") or request.session.get("door_gate") or "").strip()
    request.session["door_gate"] = gate[:30]
    return gate[:30]


def _device(request) -> str:
    return request.META.get("HTTP_USER_AGENT", "")[:200]


# --- The list of names ------------------------------------------------------------------------------


def names(request, event):
    """Everyone who has a place, to tick when they come."""
    groups = selectors.names(event)
    return render(request, "checkin/names.html", {
        "event": event, "groups": groups, "here": sum(group.here for group in groups), "total": sum(group.total for group in groups),
        "is_organiser": can(request.user, RUN_EVENT, event),
    })


@login_required
@require_POST
def tick(request, slug, registration_id):
    """Someone is here, or isn't after all. The page sends how it should be, so two volunteers who tick the same name don't
    undo each other."""
    event = _door_event(request, slug)
    registration = get_object_or_404(event.registrations, pk=registration_id)
    here = request.POST.get("here") == "1"
    if here:
        services.check_in(registration, method=CheckIn.Method.LIST, by=request.user)
    elif checkin := registration.active_checkin():
        services.undo(checkin, by=request.user, reason="The tick was taken away")
    if not registration.is_confirmed or not request.headers.get("HX-Request"):  # their place is gone: the list is shown again
        return redirect(f"{reverse('door', args=[slug])}#name-{registration.pk}")
    group = selectors.group_of(event, registration)
    return render(request, "checkin/_ticked.html", {
        "event": event, "person": next(person for person in group.people if person.pk == registration.pk), "group": group,
        **selectors.how_many(event),
    })


@login_required
@require_POST
def tick_team(request, slug, team_id):
    """Everyone in this team is here."""
    event = _door_event(request, slug)
    team = get_object_or_404(event.teams, pk=team_id)
    for registration in places(event).filter(team_membership__team=team):
        services.check_in(registration, method=CheckIn.Method.LIST, by=request.user)
    if not request.headers.get("HX-Request"):
        return redirect(f"{reverse('door', args=[slug])}#team-{team.pk}")
    return render(request, "checkin/_ticked_team.html", {
        "event": event, "group": selectors.team_group(event, team), **selectors.how_many(event),
    })


# --- The door, where people show a pass -------------------------------------------------------------


@login_required
def door(request, slug):
    event = _door_event(request, slug)
    if not event.has("pass"):
        return names(request, event)
    return render(
        request,
        "checkin/door.html",
        {"event": event, "gate": request.session.get("door_gate", ""), "is_organiser": can(request.user, RUN_EVENT, event)},
    )


@login_required
@require_POST
def scan(request, slug):
    event = _door_event(request, slug)
    result = services.scan(
        event, request.POST.get("q", ""), by=request.user, gate=_gate(request), device=_device(request)
    )
    return render(request, "checkin/_result.html", {"event": event, "result": result})


@login_required
@require_POST
def check_in_found(request, slug, registration_id):
    event = _door_event(request, slug)
    registration = get_object_or_404(Registration, pk=registration_id, event=event)
    gate = _gate(request)
    result = services.check_in(registration, method=CheckIn.Method.SEARCH, by=request.user, gate=gate)
    services._log(event, f"search: {registration.person}", result.outcome, by=request.user, gate=gate, registration=registration, device=_device(request))
    return render(request, "checkin/_result.html", {"event": event, "result": result})


@login_required
@require_POST
def undo(request, slug, checkin_id):
    event = _door_event(request, slug)
    checkin = get_object_or_404(CheckIn, pk=checkin_id, event=event)
    form = UndoForm(request.POST)
    reason = form.cleaned_data["reason"] if form.is_valid() else "Undone at the door"
    services.undo(checkin, by=request.user, reason=reason)
    return render(request, "checkin/_undone.html", {"event": event, "checkin": checkin})


@login_required
def walk_in(request, slug):
    event = _door_event(request, slug)
    form = WalkInForm(request.POST or None, event=event)
    result = None
    if request.method == "POST" and form.is_valid():
        try:
            email, kl_id = form.split_identity()
        except ValidationError:
            form.add_error("kl_id_or_email", "Enter a KL ID or a valid email address.")
        else:
            try:
                result = services.walk_in(
                    event,
                    name=form.cleaned_data["name"],
                    email=email,
                    kl_id=kl_id,
                    phone=form.cleaned_data["phone"],
                    kind=form.cleaned_data.get("kind", CheckIn.Method.WALK_IN),
                    by=request.user,
                    gate=_gate(request),
                )
            except services.WalkInError as exc:
                form.add_error("kl_id_or_email", str(exc))
            else:
                form = WalkInForm(event=event)
    return render(request, "checkin/walk_in.html", {"event": event, "form": form, "result": result})


def counts_for(event: Event) -> dict:
    active = event.checkins.filter(undone_at__isnull=True)
    registered = event.registrations.filter(status=Registration.Status.CONFIRMED, source__in=Registration.SEAT_SOURCES).count()
    by_method = dict(active.values_list("method").annotate(n=Count("id")).values_list("method", "n"))
    hour_ago = timezone.now() - timezone.timedelta(hours=1)
    return {
        "registered": registered,
        "checked_in": active.count(),
        "by_method": [(label, by_method.get(value, 0)) for value, label in CheckIn.Method.choices],
        "by_gate": active.values("gate").annotate(n=Count("id")).order_by("-n"),
        "by_member": active.values("checked_in_by__full_name", "checked_in_by__email").annotate(n=Count("id")).order_by("-n"),
        "undone": event.checkins.filter(undone_at__isnull=False).count(),
        "last_hour": active.filter(checked_in_at__gte=hour_ago).count(),
        "problems_last_hour": event.scan_logs.filter(created_at__gte=hour_ago)
        .filter(Q(outcome=ScanLog.Outcome.NOT_FOUND) | Q(outcome=ScanLog.Outcome.WRONG_EVENT) | Q(outcome=ScanLog.Outcome.ALREADY))
        .count(),
        "recent": event.checkins.select_related("registration__person", "checked_in_by")[:15],
        "updated_at": timezone.now(),
    }


@login_required
def counts(request, slug):
    event = _door_event(request, slug, RUN_EVENT)
    if not event.has("pass"):  # the list of names counts by itself
        return redirect("door", slug)
    template = "checkin/_counts_panel.html" if request.headers.get("HX-Request") else "checkin/counts.html"
    return render(request, template, {"event": event, "c": counts_for(event)})


@login_required
def join(request, slug, token):
    """The link that organisers share: whoever opens it can volunteer at the event."""
    event = get_object_or_404(Event, slug=slug, door_token=token)
    if not event.has_one_list:
        raise Http404
    if event.is_over:
        messages.error(request, "This event is over, so its link for volunteers no longer works.")
        return redirect("event_list")
    if event.jobs.volunteers().filter(person=request.user, is_active=False).exists():
        messages.error(request, "An organiser has switched you off as a volunteer for this event. Ask them first.")
        return redirect("event_list")
    if request.method == "POST":
        give_job(event, request.user, EventJob.Job.VOLUNTEER, by=request.user)
        messages.success(request, f"You're a volunteer for {event.title}. Your own name is stamped on everyone you check in.")
        return redirect("door", slug=event.slug)
    return render(request, "checkin/join.html", {"event": event})


@login_required
def door_list(request, slug):
    """The list of names on paper, for when the network fails."""
    event = _door_event(request, slug, RUN_EVENT)
    groups = selectors.names(event)
    return render(request, "checkin/door_list.html", {
        "event": event, "groups": groups, "total": sum(group.total for group in groups), "printed_at": timezone.now(),
    })


def healthz(request):
    return HttpResponse("ok", content_type="text/plain")
