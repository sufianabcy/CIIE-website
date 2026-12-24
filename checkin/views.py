"""The door of an event with a pass: the scanner, and live counts for the organisers."""

from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from access.parts import RUN_EVENT
from access.rules import can
from access.selectors import event_for
from attendance.models import Presence
from attendance.services import list_to_tick, untick
from events.models import Event
from registrations.models import Registration

from . import services
from .models import ScanLog

Outcome = ScanLog.Outcome


def _event(request, slug, action="take_attendance") -> Event:
    event = event_for(request.user, slug, action, "names")
    if not event.has_name_lists:
        raise Http404
    return event


def _who(request) -> dict:
    """Who scans, and where: written with everyone they let in."""
    gate = (request.POST.get("gate") or request.session.get("door_gate") or "").strip()[:30]
    request.session["door_gate"] = gate
    return {"by": request.user, "gate": gate, "device": request.META.get("HTTP_USER_AGENT", "")}


@login_required
def door(request, slug):
    event = _event(request, slug)
    if not event.has("pass"):
        return redirect("who_came", slug)
    return render(request, "checkin/door.html", {
        "event": event, "on": list_to_tick(event), "gate": request.session.get("door_gate", ""),
        "is_organiser": can(request.user, RUN_EVENT, event),
    })


@login_required
@require_POST
def scan(request, slug):
    event = _event(request, slug)
    on = list_to_tick(event)
    result = services.scan(on, request.POST.get("q", ""), **_who(request))
    return render(request, "checkin/_result.html", {"event": event, "on": on, "result": result})


@login_required
@require_POST
def check_in_found(request, slug, registration_id):
    event = _event(request, slug)
    registration = get_object_or_404(event.registrations.select_related("person"), pk=registration_id)
    on = list_to_tick(event)
    result = services.check_in_found(on, registration, **_who(request))
    return render(request, "checkin/_result.html", {"event": event, "on": on, "result": result})


@login_required
@require_POST
def undo(request, slug, presence_id):
    event = _event(request, slug)
    presence = get_object_or_404(Presence.objects.select_related("list", "registration__person"), pk=presence_id, list__event=event)
    untick(presence.list, presence.registration, by=request.user, why="Undone at the door")
    return render(request, "checkin/_undone.html", {"event": event, "person": presence.registration.person})


def _counts(on) -> dict:
    noted, hour_ago = on.presences.all(), timezone.now() - timedelta(hours=1)
    here = noted.filter(is_here=True)
    problems = [Outcome.NOT_FOUND, Outcome.WRONG_EVENT, Outcome.ALREADY]
    return {
        "registered": on.event.registrations.with_a_place().filter(source__in=Registration.SEAT_SOURCES).count(),
        "here": here.count(),
        "by_how": [(Presence.How(how).label, n) for how, n in here.order_by().values_list("how").annotate(n=Count("pk")).order_by("-n")],
        "by_gate": here.order_by().values("gate").annotate(n=Count("pk")).order_by("-n"),
        "by_member": here.order_by().values("by__full_name", "by__email").annotate(n=Count("pk")).order_by("-n"),
        "undone": noted.filter(is_here=False).count(),
        "last_hour": here.filter(at__gte=hour_ago).count(),
        "problems_last_hour": on.event.scan_logs.filter(created_at__gte=hour_ago, outcome__in=problems).count(),
        "recent": noted.select_related("registration__person", "by")[:15],
        "updated_at": timezone.now(),
    }


@login_required
def counts(request, slug):
    event = _event(request, slug, RUN_EVENT)
    if not event.has("pass"):  # the list of names counts by itself
        return redirect("who_came", slug)
    template = "checkin/_counts_panel.html" if request.headers.get("HX-Request") else "checkin/counts.html"
    return render(request, template, {"event": event, "c": _counts(list_to_tick(event))})
