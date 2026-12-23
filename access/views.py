"""An event's People page, the same for every kind of event: who organises it, who volunteers, and what each may do."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import capfirst
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from hackathon.services import RoomsRefused, set_volunteer_rooms
from people.finder import find_or_create, search
from people.logins import login_states
from people.models import Person

from .forms import JobForm, NewPersonForm
from .models import EventJob
from .parts import PRESETS
from .rules import Rights
from .selectors import event_for
from .services import change_job, give_job, remove_job

Job = EventJob.Job
GIVEN_HERE = (Job.ORGANISER, Job.VOLUNTEER)


def _jobs_they_give(rights) -> list:
    return [job for job in GIVEN_HERE if rights.can_give(job)]


@never_cache
@login_required
def people(request, slug):
    event = event_for(request.user, slug)
    rights = Rights(request.user, event)
    gives = _jobs_they_give(rights)
    rows = list(event.jobs.filter(job__in=GIVEN_HERE).select_related("person").prefetch_related("rooms"))
    query = " ".join(request.GET.get("q", "").split())
    here = {(row.person_id, row.job) for row in rows}
    found = [(person, [(job, (person.pk, job) in here) for job in gives]) for person in search(query)] if gives else []
    # At a hackathon an admin can email people a temporary password, and sees who has one.
    logins = login_states(row.person for row in rows) if rights.is_admin and event.is_hackathon else {}
    lists = [(job, [(row, logins.get(row.person_id)) for row in rows if row.job == job], job in gives,
              rights.is_admin or (job == Job.VOLUNTEER and event.is_hackathon))  # what JobForm has something for
             for job in GIVEN_HERE]
    return render(request, "access/people.html", {
        "event": event, "can": rights, "lists": lists, "gives": gives, "query": query, "found": found,
        "join_url": request.build_absolute_uri(reverse("door_join", args=[slug, event.door_token]))
        if Job.VOLUNTEER in gives and not event.is_hackathon and not event.is_over else "",
    })


def _after_giving(request, row, new):
    """Where to go when someone has a job: on to their rooms or switches, where there is something to choose."""
    messages.success(request, f"{row.person.display_name} {'is now' if new else 'already was'} {'an' if row.job == Job.ORGANISER else 'a'} "
                              f"{row.get_job_display().lower()} here.")
    if row.job == Job.ORGANISER or row.event.is_hackathon:
        return redirect("event_job", row.event.slug, row.pk)
    return redirect("event_people", row.event.slug)


@login_required
@require_POST
def give(request, slug):
    """Someone found by the search gets a job, on the account they have."""
    event = event_for(request.user, slug)
    if request.POST.get("job") not in _jobs_they_give(Rights(request.user, event)):
        raise PermissionDenied
    person = get_object_or_404(Person, pk=request.POST.get("person"), is_active=True)
    return _after_giving(request, *give_job(event, person, request.POST["job"], by=request.user))


@never_cache
@login_required
def add(request, slug):
    """Someone who isn't on the portal yet gets an account and a job. When they are here after all, their account gets it."""
    event = event_for(request.user, slug)
    gives = _jobs_they_give(Rights(request.user, event))
    if not gives:
        raise PermissionDenied
    searched = request.GET.get("q", "")
    box = "email" if "@" in searched else "id_number" if any(c.isdigit() for c in searched) else "name"
    form = NewPersonForm(request.POST or None, jobs=gives, initial={box: searched, "job": Job.VOLUNTEER})
    if request.method == "POST" and form.is_valid():
        found = find_or_create(**form.person())
        if not found.problem:
            return _after_giving(request, *give_job(event, found.person, form.job, by=request.user))
        form.add_error(None, f"{capfirst(found.problem)}.")
    return render(request, "access/add.html", {"event": event, "form": form})


def _job_here(request, slug, pk):
    """(their row, my rights) for a job at this event that I may change."""
    event = event_for(request.user, slug)
    rights = Rights(request.user, event)
    row = get_object_or_404(event.jobs.filter(job__in=GIVEN_HERE).select_related("person"), pk=pk)
    if not rights.can_give(row.job):
        raise PermissionDenied
    return row, rights


@never_cache
@login_required
def job(request, slug, pk):
    """What one person does here: their rooms, and for admins the switches. Nobody else changes what a job allows."""
    row, rights = _job_here(request, slug, pk)
    presets = PRESETS if rights.is_admin and row.job == Job.ORGANISER and row.event.is_hackathon else {}
    _, _, filled_in = presets.get(request.GET.get("preset"), ("", "", None))
    form = JobForm(request.POST or None, row=row, switches=rights.is_admin, parts=filled_in)
    if not form.fields:
        raise Http404
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                if rights.is_admin:
                    change_job(row, switches=form.switches, is_active=form.cleaned_data["is_active"])
                if "rooms" in form.fields:
                    set_volunteer_rooms(row, form.cleaned_data["rooms"])
        except RoomsRefused as exc:
            form.add_error("rooms", str(exc))
        else:
            messages.success(request, f"Saved {row.person.display_name}.")
            return redirect("event_people", slug)
    return render(request, "access/job.html", {
        "event": row.event, "row": row, "form": form, "filled_in": filled_in is not None,
        "presets": [(key, label, help_text) for key, (label, help_text, _) in presets.items()],
    })


@login_required
@require_POST
def remove(request, slug, pk):
    row, _ = _job_here(request, slug, pk)
    remove_job(row)
    messages.success(request, f"{row.person.display_name} is no longer {'an' if row.job == Job.ORGANISER else 'a'} "
                              f"{row.get_job_display().lower()} here.")
    return redirect("event_people", slug)
