"""Who came to an event where names are ticked: the page to tick them on the day, and for the organisers the lists themselves.
Classrooms, each with a link of its own, are in room_views.py."""

import json
from contextlib import contextmanager

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import BadRequest, PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.parts import RUN_EVENT
from access.rules import Rights
from access.selectors import event_for
from events.models import Event

from . import services
from .forms import AddSomeoneForm, ListForm
from .models import AttendanceList
from .selectors import (
    days_without_a_list, group_of, groups_on, here_on_each, how_many, list_now, lists_of, people_on, rounds_without_a_list, team_group,
)
from .services import AttendanceError

LONGEST_WAIT = 14 * 24 * 60 * 60  # in seconds: a phone that says more has a broken clock
EMPTY_LINES = 25  # to write on, on the printed list of an event where anyone can just come


def _event(request, slug, action="take_attendance") -> Event:
    event = event_for(request.user, slug, action, "names")
    if not event.has_name_lists:
        raise Http404
    return event


def _list(request, slug, pk, action="take_attendance") -> AttendanceList:
    event = _event(request, slug, action)
    return get_object_or_404(event.attendance_lists.filter(room=None).select_related("round"), pk=pk)


# --- On the day -------------------------------------------------------------------------------------


@never_cache
@login_required
def who_came(request, slug, pk=None):
    """Everyone on a list, to tick when they come. Without the number of a list in the address it is the one for now."""
    event = _event(request, slug)
    lists = lists_of(event) or [services.first_list(event)]
    on = next((one for one in lists if one.pk == pk), None) if pk else list_now(lists)
    if on is None:
        raise Http404
    groups, rights = groups_on(on), Rights(request.user, event)
    return render(request, "attendance/who_came.html", {
        "event": event, "on": on, "lists": lists, "groups": groups, "can": rights, "organises": rights.can_everywhere("take_attendance"),
        "here": sum(group.here for group in groups), "total": sum(group.total for group in groups),
    })


def _after_a_tick(request, on, template, anchor, **context):
    """Only what changed on the page. A browser without JavaScript gets the whole page again, at the same place."""
    if not request.headers.get("HX-Request"):
        return redirect(f"{on.get_absolute_url()}#{anchor}")
    return render(request, template, {"event": on.event, "on": on, **context, **how_many(on)})


@login_required
@require_POST
def tick(request, slug, pk, registration_id):
    """Someone is here, or isn't after all. The page sends how it should be, so two volunteers who tick the same name don't
    undo each other."""
    on = _list(request, slug, pk)
    registration = get_object_or_404(on.event.registrations.select_related("person"), pk=registration_id)
    if request.POST.get("here") == "1":
        try:
            services.note(on, registration, True, by=request.user)
        except AttendanceError as why:  # they gave their place back while the page was open
            messages.error(request, str(why))
            return HttpResponse(headers={"HX-Refresh": "true"}) if request.headers.get("HX-Request") else redirect(on)
    else:
        services.untick(on, registration, by=request.user)
        if not people_on(on).filter(pk=registration.pk).exists():
            return _after_a_tick(request, on, "attendance/_ticked.html", "names")
    group = group_of(on, registration)
    person = next(person for person in group.people if person.pk == registration.pk)
    return _after_a_tick(request, on, "attendance/_ticked.html", f"name-{registration.pk}", group=group, person=person)


@login_required
@require_POST
def tick_team(request, slug, pk, team_id):
    """Everyone in this team is here."""
    on = _list(request, slug, pk)
    team = get_object_or_404(on.event.teams, pk=team_id)
    services.tick_team(on, team, by=request.user)
    return _after_a_tick(request, on, "attendance/_ticked_team.html", f"team-{team.pk}", group=team_group(on, team))


def _what_waited(sent: str) -> list[tuple[int | str, bool, int]]:
    """"48:1:312,#2300012345:1:20", as static/js/names.js sends it: the place with the id 48 was ticked 312 seconds ago, and the
    ID number 2300012345 was typed 20 seconds ago."""
    try:
        ticks = [tick.split(":") for tick in sent.split(",")]
        return [(who[1:] if who.startswith("#") else int(who), here == "1", min(max(int(ago), 0), LONGEST_WAIT)) for who, here, ago in ticks]
    except ValueError:
        raise BadRequest from None


def _who_is_here(came) -> str:
    """What services.add_ids() did, in one sentence."""
    if len(came) == 1:
        [(presence, is_new)] = came
        return f"{presence.registration.person.display_name} {'is here' if is_new else 'was here already'}."
    more = sum(is_new for _, is_new in came)
    if came and not more:
        return "They were all here already."
    return f"{more} more {'person is' if more == 1 else 'people are'} here." if came else ""


@login_required
@require_POST
def tick_later(request, slug, pk):
    """The ticks that waited on a phone while it had no connection, and the ID numbers that were typed, all together."""
    on = _list(request, slug, pk)
    came, refused = services.note_what_waited(on, _what_waited(request.POST.get("ticks", "")), by=request.user)
    return HttpResponse(status=204, headers={"HX-Trigger": json.dumps({"ticks-sent": {"says": _who_is_here(came), "refused": refused}})})


@login_required
@require_POST
def type_ids(request, slug, pk):
    """The ID numbers of whoever came, from a browser without JavaScript."""
    on = _list(request, slug, pk)
    came, refused = services.add_ids(on, request.POST.get("ids", ""), by=request.user)
    if came:
        messages.success(request, _who_is_here(came))
    for why in refused:
        messages.error(request, why)
    return redirect(on)


@never_cache
@login_required
def add(request, slug, pk):
    """Someone came who isn't on the list. id in the address is what was typed there and wasn't found: from it, back to the list."""
    on, not_found = _list(request, slug, pk), request.GET.get("id", "")
    form = AddSomeoneForm(request.POST or None, event=on.event, initial={"kl_id_or_email": not_found})
    if request.method == "POST" and form.is_valid():
        try:
            presence, is_new = services.add_someone(on, by=request.user, gate=request.session.get("door_gate", ""), **form.who())
        except AttendanceError as why:
            form.add_error(why.box, str(why))
        else:
            name = presence.registration.person.display_name
            messages.success(request, f"{name} is on the list and has a tick." if is_new else f"{name} had a tick already.")
            return redirect(on if not_found else request.path)
    return render(request, "attendance/add.html", {"event": on.event, "on": on, "form": form, "several": len(lists_of(on.event)) > 1})


# --- For the organisers -----------------------------------------------------------------------------


@never_cache
@login_required
def to_print(request, slug, pk=None):
    """The list on paper, for when the internet fails."""
    on = _list(request, slug, pk, RUN_EVENT) if pk else services.list_to_tick(_event(request, slug, RUN_EVENT))
    groups = groups_on(on)
    return render(request, "attendance/print.html", {
        "event": on.event, "on": on, "groups": groups, "total": sum(group.total for group in groups), "printed_at": timezone.now(),
        "several": len(lists_of(on.event)) > 1, "empty_lines": range(EMPTY_LINES if on.event.is_walk_in else 0),
    })


@contextmanager
def _told(request, done: str):
    """The next page says that it is done, or why it can't be."""
    try:
        yield
    except AttendanceError as why:
        messages.error(request, str(why))
    else:
        messages.success(request, done)


def _their_event(request, slug) -> Event:
    """For organisers who take attendance at the whole event, not for volunteers."""
    event = _event(request, slug)
    if not Rights(request.user, event).can_everywhere("take_attendance"):
        raise PermissionDenied
    return event


@never_cache
@login_required
def lists(request, slug):
    """The lists of an event. Most need only the one that is there already."""
    event = _their_event(request, slug)
    form = ListForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            on = services.add_list(event, form.cleaned_data["name"], form.cleaned_data["starts_at"], by=request.user)
        except AttendanceError as why:
            form.add_error(why.box, str(why))
        else:
            messages.success(request, f"{on.label} has a list of its own now.")
            return redirect("name_lists", slug)
    on_it, here = lists_of(event) or [services.first_list(event)], here_on_each(event)
    return render(request, "attendance/lists.html", {
        "event": event, "form": form, "rows": [(one, here.get(one.pk, 0)) for one in on_it],
        "days": days_without_a_list(event, on_it), "rounds": rounds_without_a_list(event, on_it),
    })


@login_required
@require_POST
def lists_for_all(request, slug):
    """A list for each day, or for each round."""
    event = _their_event(request, slug)
    if request.POST.get("of") == "days":
        services.one_for_each_day(event, by=request.user)
        messages.success(request, "Each day has a list of its own now.")
    else:
        services.one_for_each_round(event, by=request.user)
        messages.success(request, "Each round has a list of its own now, with only the teams that go on to it.")
    return redirect("name_lists", slug)


@login_required
@require_POST
def list_rename(request, slug, pk):
    _their_event(request, slug)
    on = _list(request, slug, pk)
    with _told(request, "Saved."):
        services.rename_list(on, request.POST.get("name", ""))
    return redirect("name_lists", slug)


@login_required
@require_POST
def list_remove(request, slug, pk):
    _their_event(request, slug)
    on = _list(request, slug, pk)
    with _told(request, f"The list {on.label} is gone."):
        services.remove_list(on)
    return redirect("name_lists", slug)
