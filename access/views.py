"""Who does what at an event: one page, the same for every kind of event, to see it and to give people their jobs. And the
admins' list of who may start new events."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.text import capfirst, get_text_list
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from attendance.selectors import where_to_tick
from events.models import Event
from hackathon.services import RoomsRefused, set_volunteer_rooms
from judging.selectors import judged_teams
from people.finder import find_or_create, search
from people.logins import login_states
from people.models import Person
from teams.selectors import mentored_teams, teams_to_mentor
from teams.services import claim_teams

from .decorators import admins_only
from .forms import JobForm, NewPersonForm
from .models import EventJob, EventStarter
from .parts import jobs_at, presets_for
from .rules import Rights
from .selectors import event_for, own_password_only
from .services import change_job, give_job, let_start_events, remove_job, stop_starting_events

Job = EventJob.Job


def _jobs_listed(event) -> list:
    """The jobs on this event's page. A hackathon's judges are on its Faculty page."""
    return [Job(job) for job in jobs_at(event) if not (job == Job.JUDGE and event.is_hackathon)]


def _jobs_they_give(rights, event) -> list:
    return [job for job in _jobs_listed(event) if rights.can_give(job)]


def _may_have(person, job) -> bool:
    return person.is_faculty or job not in EventJob.FOR_FACULTY


def _typed(request) -> str:
    """What was typed in the search box."""
    return " ".join(request.GET.get("q", "").split())


@never_cache
@login_required
def people(request, slug):
    event = event_for(request.user, slug)
    rights = Rights(request.user, event)
    gives = _jobs_they_give(rights, event)
    rows = list(event.jobs.filter(job__in=_jobs_listed(event)).select_related("person").prefetch_related("rooms"))
    query = _typed(request)
    here = {(row.person_id, row.job) for row in rows}
    found = [(person, [(job, (person.pk, job) in here) for job in gives if _may_have(person, job)]) for person in search(query)] if gives else []
    _add_teams(rows, event)
    _add_logins(rows, rights, event, request.user)
    lists = [(job, [row for row in rows if row.job == job], job in gives, _can_be_changed(job, rights, event), _may_send_login(job, rights, event))
             for job in _jobs_listed(event)]
    return render(request, "access/people.html", {
        "event": event, "can": rights, "lists": lists, "gives": gives, "query": query, "found": found,
        "join_url": request.build_absolute_uri(reverse("volunteer_join", args=[slug, event.door_token]))
        if Job.VOLUNTEER in gives and event.has_name_lists and not event.is_over else "",
    })


def _add_teams(rows, event) -> None:
    """row.teams: the ones that a judge marks, or that a mentor guides."""
    judged = judged_teams(event) if event.has("judges") else {}
    mentored = mentored_teams(event) if event.has("mentors") else {}
    for row in rows:
        row.teams = {Job.JUDGE: judged, Job.MENTOR: mentored}.get(row.job, {}).get(row.person_id, [])


def _may_send_login(job, rights, event) -> bool:
    """Whether they may email the people with this job a temporary password (hackathon.manage_views.login_details)."""
    return event.has("teams") and (rights.is_admin or (job == Job.JUDGE and rights.can("make_logins")))


def _add_logins(rows, rights, event, by) -> None:
    """row.login: how someone's login details stand, for whoever may send them; row.may_send: whether they may to this person."""
    rows = [row for row in rows if _may_send_login(row.job, rights, event)]
    people = [row.person for row in rows]
    states, left_out = login_states(people), own_password_only(people, by)
    for row in rows:
        row.login = states[row.person_id]
        row.may_send = bool(row.person.email) and row.person_id not in left_out


def _can_be_changed(job, rights, event) -> bool:
    """Whether the page of someone with this job (see job() and JobForm) has anything for this person to change."""
    return job == Job.JUDGE or (job != Job.MENTOR and (rights.is_admin or (job == Job.VOLUNTEER and event.has("rooms"))))


def _the_job(row) -> str:
    return f"{'an' if row.job == Job.ORGANISER else 'a'} {row.get_job_display().lower()}"


def _names(teams) -> str:
    return get_text_list([team.name for team in teams], "and")


def _after_giving(request, row, new):
    """Where to go when someone has a job: on to their rooms or switches, where there is something to choose."""
    messages.success(request, f"{row.person.display_name} {'is now' if new else 'already was'} {_the_job(row)} here.")
    if row.job == Job.MENTOR:
        if teams := claim_teams(row):
            messages.info(request, f"The teams that already named them are theirs now: {_names(teams)}.")
    elif row.job == Job.ORGANISER or (row.job == Job.VOLUNTEER and row.event.has("rooms")):
        return redirect("event_job", row.event.slug, row.pk)
    return redirect("event_people", row.event.slug)


@login_required
@require_POST
def give(request, slug):
    """Someone found by the search gets a job, on the account they have."""
    event = event_for(request.user, slug)
    given = request.POST.get("job")
    if given not in _jobs_they_give(Rights(request.user, event), event):
        raise PermissionDenied
    person = get_object_or_404(Person, pk=request.POST.get("person"), is_active=True)
    if not _may_have(person, given):
        raise PermissionDenied
    return _after_giving(request, *give_job(event, person, given, by=request.user))


@never_cache
@login_required
def add(request, slug):
    """Someone who isn't on the portal yet gets an account and a job. When they are here after all, their account gets it."""
    event = event_for(request.user, slug)
    gives = _jobs_they_give(Rights(request.user, event), event)
    if not gives:
        raise PermissionDenied
    searched = request.GET.get("q", "")
    box = "email" if "@" in searched else "id_number" if any(c.isdigit() for c in searched) else "name"
    job = request.GET.get("job") if request.GET.get("job") in gives else Job.VOLUNTEER if Job.VOLUNTEER in gives else gives[0]
    form = NewPersonForm(request.POST or None, jobs=gives, initial={box: searched, "job": job,
                                                                    "kind": "faculty" if job in EventJob.FOR_FACULTY else "student"})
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
    row = get_object_or_404(event.jobs.filter(job__in=_jobs_listed(event)).select_related("person"), pk=pk)
    if not rights.can_give(row.job):
        raise PermissionDenied
    return row, rights


@never_cache
@login_required
def job(request, slug, pk):
    """What one person does here: their rooms, and for admins the switches. Nobody else changes what a job allows."""
    row, rights = _job_here(request, slug, pk)
    presets = presets_for(row.event) if rights.is_admin and row.job == Job.ORGANISER else {}
    _, _, filled_in = presets.get(request.GET.get("preset"), ("", "", None))
    form = JobForm(request.POST or None, row=row, switches=rights.is_admin, parts=filled_in)
    if not form.fields:
        raise Http404
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                if "is_active" in form.fields:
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
    teams = teams_to_mentor(row) if row.job == Job.MENTOR else []
    if teams:
        messages.error(request, f"{row.person.display_name} still mentors {_names(teams)}. Choose another mentor on each team's page first.")
    elif row.job == Job.JUDGE and row.assignments.exists():
        change_job(row, is_active=False)
        messages.warning(request, f"{row.person.display_name} already has teams to mark, so they were switched off instead. "
                                  "They can't give marks any more, and the marks they gave stay.")
    else:
        remove_job(row)
        messages.success(request, f"{row.person.display_name} is no longer {_the_job(row)} here.")
    return redirect("event_people", slug)


@never_cache
@login_required
def volunteer_join(request, slug, token):
    """The link that organisers share: whoever opens it can become a volunteer at the event."""
    event = get_object_or_404(Event, slug=slug, door_token=token)
    if not event.has_name_lists:
        raise Http404
    if event.is_over:
        messages.error(request, "This event is over, so its link for volunteers no longer works.")
        return redirect("event_list")
    if event.jobs.volunteers().filter(person=request.user, is_active=False).exists():
        messages.error(request, "An organiser has switched you off as a volunteer for this event. Ask them first.")
        return redirect("event_list")
    if request.method == "POST":
        give_job(event, request.user, Job.VOLUNTEER, by=request.user)
        messages.success(request, f"You're a volunteer for {event.title}. Your name is kept with everyone you tick.")
        return redirect(where_to_tick(event))
    return render(request, "access/join.html", {"event": event})


@never_cache
@admins_only
def starters(request):
    """Who may start new events, besides the admins."""
    if request.method == "POST":
        person = get_object_or_404(Person, pk=request.POST.get("person"))
        if request.POST.get("do") == "remove":
            stop_starting_events(person)
            messages.success(request, f"{person.display_name} can't start new events any more.")
        else:
            let_start_events(person, by=request.user)
            messages.success(request, f"{person.display_name} can start events now.")
        return redirect("event_starters")
    query, rows = _typed(request), EventStarter.objects.select_related("person")
    listed = {row.person_id for row in rows}
    found = [(person, person.is_portal_admin or person.pk in listed) for person in search(query)]
    return render(request, "access/starters.html", {"rows": rows, "query": query, "found": found})
