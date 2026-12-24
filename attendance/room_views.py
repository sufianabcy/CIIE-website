"""Attendance room by room, at an event with rooms. An admin makes a link for a classroom that works for so many minutes.
Whoever takes attendance there signs in, opens it and ticks who is there. After that the list is final: admins add latecomers
and correct it, and everyone else asks them to."""

from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.rules import is_admin
from access.selectors import event_for
from people.services import issue_temp_password

from . import services
from .forms import LinksForm, TakersForm
from .models import AttendanceList, ChangeRequest
from .selectors import classrooms, groups_on, in_room_now, may_take, people_on, with_presence
from .services import AttendanceError

NEW_PASSWORD_DAYS = 7


def _admins_event(request, slug):
    event = event_for(request.user, slug, block="rooms")
    if not is_admin(request.user):
        raise PermissionDenied
    return event


def _back(request, address):
    """To the page that the button was on, or to this one."""
    page = request.POST.get("next", "")
    return redirect(page if url_has_allowed_host_and_scheme(page, allowed_hosts=None) else address)


def _id(text) -> int:
    """The number that a button or a box sends, or 0, which nothing has."""
    return int(text) if text.isdecimal() else 0


def _ids(texts) -> set[int]:
    return {_id(text) for text in texts}


# --- For admins -------------------------------------------------------------------------------------


@never_cache
@login_required
def classroom_lists(request, slug):
    """Make links, see how each classroom stands, and answer requests."""
    event = _admins_event(request, slug)
    form = LinksForm(request.POST or None, event=event)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        made = services.make_links(event, data["rooms"], data["name"], data["opens_at"] or timezone.now(), data["minutes"], by=request.user)
        messages.success(request, f"{len(made)} attendance link{'s' if len(made) != 1 else ''} made. Copy each link for its "
                                  "classroom's attendance-takers; they also see open links on their page.")
        return redirect("classroom_lists", slug)
    waiting = ChangeRequest.objects.filter(list__event=event, status=ChangeRequest.Status.PENDING)
    return render(request, "attendance/classrooms.html", {
        "event": event, "form": form, "rows": [(row, request.build_absolute_uri(row.list.get_absolute_url())) for row in classrooms(event)],
        "waiting": waiting.select_related("list__room", "registration__person", "requested_by"),
    })


@never_cache
@login_required
def classroom_list(request, slug, pk):
    """One classroom: add latecomers and correct marks at any time, or end the link early."""
    event = _admins_event(request, slug)
    on = get_object_or_404(event.attendance_lists.exclude(room=None).select_related("room"), pk=pk)
    if request.method == "POST":
        _change(request, on)
        return _back(request, reverse("classroom_list", args=[slug, pk]))
    came_later = in_room_now(on).exclude(pk__in=people_on(on).values("pk"))
    return render(request, "attendance/classroom.html", {
        "event": event, "on": on, "groups": groups_on(on), "came_later": with_presence(on, came_later),
        "link": request.build_absolute_uri(on.get_absolute_url()),
        "requests": on.requests.select_related("registration__person", "requested_by"),
    })


def _change(request, on) -> None:
    action = request.POST.get("action")
    if action == "end" and not on.is_final():
        services.end_link(on)
        messages.success(request, "The link has ended. This attendance is final.")
    elif action in ("present", "absent"):
        registration = get_object_or_404(on.event.registrations.select_related("person"), pk=_id(request.POST.get("registration", "")))
        try:
            presence = services.correct(on, registration, action == "present", by=request.user)
        except AttendanceError as why:
            messages.error(request, str(why))
        else:
            messages.success(request, f"{registration.person.display_name}: {'present' if presence.is_here else 'absent'} "
                                      f"({presence.get_how_display().lower()}).")


@login_required
@require_POST
def request_decide(request, slug, pk):
    event = _admins_event(request, slug)
    asked = get_object_or_404(ChangeRequest.objects.select_related("list__room", "registration__person"), pk=pk, list__event=event)
    try:
        services.decide(asked, request.POST.get("decision") == "approve", request.POST.get("note", ""), by=request.user)
    except AttendanceError as why:
        messages.error(request, str(why))
    else:
        messages.success(request, f"Request for {asked.registration.person.display_name} {asked.get_status_display().lower()}.")
    return _back(request, reverse("classroom_lists", args=[slug]))


@never_cache
@login_required
def takers(request, slug):
    """Accounts for the people who take attendance: new ones, or a new password for one of them."""
    event = _admins_event(request, slug)
    is_reset = request.POST.get("action") == "reset"
    form, made = TakersForm(None if is_reset else request.POST or None, event=event), []
    if is_reset:
        person = get_object_or_404(event.jobs.volunteers(), pk=_id(request.POST.get("volunteer", ""))).person
        if person.is_staff or person.is_superuser or person == request.user:
            raise PermissionDenied
        made = [(person, issue_temp_password(person, timezone.now() + timedelta(days=NEW_PASSWORD_DAYS)))]
    elif request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        made = services.make_takers(event, data["names"], data["rooms"], data["days"], by=request.user)
    return render(request, "attendance/takers.html", {
        "event": event, "form": form, "made": made, "signin_url": settings.SITE_URL + reverse("signin"),
        "takers": event.jobs.volunteers().select_related("person").prefetch_related("rooms"),
    })


# --- For whoever takes attendance -------------------------------------------------------------------


def _save(request, on) -> list[str]:
    """Save the ticks of the page, or send a request to the admins. Says what became of it."""
    sent = request.POST
    if sent.get("action") == "request":
        asked = services.ask_for_a_change(on, _id(sent.get("registration", "")), sent.get("kind", ""), sent.get("want_here") == "1",
                                          sent.get("note", ""), by=request.user)
        return [f"Request sent for {asked.registration.person.display_name}. An admin will decide."]
    return services.take(on, by=request.user, shown=_ids(sent.get("shown", "").split(",")), before=_ids(sent.get("before", "").split(",")),
                         ticked=_ids(sent.getlist("here")))


@never_cache
@login_required
def take(request, token):
    """The link of a classroom: tick who is there, while it is open."""
    on = get_object_or_404(AttendanceList.objects.exclude(room=None).select_related("room", "event"), token=token)
    if not may_take(request.user, on):
        raise PermissionDenied
    if request.method == "POST":
        try:
            said, *more = _save(request, on)
        except AttendanceError as why:
            messages.error(request, str(why))
        else:
            messages.success(request, said)
            for words in more:
                messages.warning(request, words)
        return redirect(on)
    groups = groups_on(on)
    people = [person for group in groups for person in group.people]
    return render(request, "attendance/take.html", {
        "event": on.event, "on": on, "groups": groups, "people": people, "kinds": ChangeRequest.Kind.choices,
        "shown": ",".join(str(person.pk) for person in people), "before": ",".join(str(person.pk) for person in people if person.is_here),
        "is_noted": any(person.presence for person in people),
        "my_requests": on.requests.filter(requested_by=request.user).select_related("registration__person"),
    })
