"""The pages where an event's teams, rooms, faculty, rounds and rubric, allocations and detail fields are changed, and the
students of a hackathon. None of it is changed in the Django admin.

Every organiser of the event can open the lists; each change needs the matching switch (access/parts.py). An event only
has the pages of its own blocks (events/blocks.py). Whoever takes part in another kind of event is on the People page
(registrations/manage_views.py), and the organisers, volunteers and mentors are on Who does what (access/views.py).
"""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.forms import inlineformset_factory
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.utils.text import capfirst, slugify

from access.models import EventJob
from access.parts import RUN_EVENT
from access.rules import Rights, can, is_admin, must
from access.selectors import event_for, own_password_only
from access.services import change_job, give_job, remove_job
from attendance.services import AttendanceError, clear_room
from events.fields import MomentInput
from people.logins import TEMP_PASSWORD_DAYS, login_states, send_login_details
from people.models import Person
from registrations.models import Registration
from registrations.selectors import everyone_at
from registrations.services import RegistrationError, add_person, cancel, cancel_all
from teams import services as team_tools
from teams.selectors import teams_in_order

from . import fields as detail_fields
from . import judging_views, services
from . import rooms as room_tools
from .forms import BaseCriterionFormSet
from .models import Assignment, Criterion, FieldDefinition, Room, Round, Team
from .selectors import events_to_copy_from


def _ctx(request, event, section, **extra):
    """What every page here shows: the event, which page we are on, and what this person may do."""
    return {"event": event, "section": section, "can": Rights(request.user, event), "is_admin": is_admin(request.user), **extra}


def _url(event, name, *args):
    return reverse(f"hackathon_manage_{name}", args=[event.slug, *args])


def _style(form):
    for field in form.fields.values():
        widget = field.widget
        if isinstance(widget, (forms.CheckboxInput,)):
            widget.attrs.setdefault("class", "form-check-input")
        elif isinstance(widget, forms.Select):
            widget.attrs.setdefault("class", "form-select")
        else:
            widget.attrs.setdefault("class", "form-control")
    return form


def _list(request, event, section, title, headers, rows, add_url=None, intro="", add_label="Add", import_kind=None, filters=None,
          extra_url=None, extra_label="", bulk=None, **extra):
    """rows: (cells, edit url, delete url, send button, id for the ticked-rows actions). bulk: {"url", "actions":
    [(value, label, confirm text with N for the count)], "teams" or "rooms" for the actions that need one}."""
    rows = [{"cells": r[0], "edit": r[1] if len(r) > 1 else None, "delete": r[2] if len(r) > 2 else None,
             "send": r[3] if len(r) > 3 else None, "id": r[4] if len(r) > 4 else None} for r in rows]
    if bulk is not None and not bulk.get("actions"):
        bulk = None
    import_url = None
    if import_kind and can(request.user, "import", event):
        import_url = reverse("hackathon_import_start", args=[event.slug]) + f"?kind={import_kind}"
    return render(request, "hackathon/manage_list.html", _ctx(
        request, event, section, title=title, headers=headers, rows=rows, add_url=add_url, intro=intro, add_label=add_label,
        import_url=import_url, filters=filters or [], extra_url=extra_url, extra_label=extra_label, bulk=bulk, **extra,
    ))


def _form(request, event, section, title, forms_, back, delete_url=None, extra_template=None, **extra):
    return render(request, "hackathon/manage_form.html", _ctx(
        request, event, section, title=title, forms=forms_, back=back, delete_url=delete_url, extra_template=extra_template, **extra,
    ))


# --- Students ---------------------------------------------------------------------------


def _student_regs(event):
    return everyone_at(event).select_related("person", "team_membership__team__room")


def _hackathon(request, slug, right=RUN_EVENT):
    """The hackathon at this address, for whoever has this right there."""
    event = event_for(request.user, slug, right)
    if not event.is_hackathon:
        raise Http404
    return event


@never_cache
@login_required
def students(request, slug):
    """Every student of a hackathon, with their team and their room."""
    event = event_for(request.user, slug)
    if not event.is_hackathon:
        return redirect("participants", slug)
    in_teams, in_rooms = event.has("teams"), event.has("rooms")
    defs = [d for d in detail_fields.ensure_fields(event, "student") if not d.builtin]
    can_edit = can(request.user, "edit_teams", event)
    details = {d.person_id: d.values for d in event.person_details.all()}
    rows = []
    regs = list(_student_regs(event))
    regs_exist = bool(regs) or event.teams.exists()
    no_team = in_teams and request.GET.get("no_team") == "1"
    if no_team:
        regs = [r for r in regs if not hasattr(r, "team_membership")]
    can_send = can_send_logins(request.user, event, "students")
    states = login_states([r.person for r in regs]) if can_send else {}
    for r in regs:
        p = r.person
        team = r.team_membership.team if hasattr(r, "team_membership") else None
        vals = details.get(p.pk, {})
        rows.append((
            [p.display_name, p.email or "", p.student_id]
            + ([team.name if team else "—"] if in_teams else []) + ([team.room.name if team and team.room else "—"] if in_rooms else [])
            + [detail_fields.display(d, vals.get(d.key)) for d in defs] + ([_state_cell(states[p.pk])] if can_send else []),
            _url(event, "student_edit", r.pk) if can_edit else None,
            None,
            _send_button(request, event, "students", p, states.get(p.pk)) if can_send else None,
            r.pk,
        ))
    headers = (["Name", "Email", "KL ID"] + (["Team"] if in_teams else []) + (["Room"] if in_rooms else []) + [d.label for d in defs]
               + (["Login details"] if can_send else []))
    return _list(request, event, "students", "Students", headers, rows,
                 add_url=_url(event, "student_add") if can_edit else None, add_label="Add a student",
                 import_kind="students" if event.has("excel") else None,
                 filters=[("All students", "?", not no_team), ("Not in a team", "?no_team=1", no_team)] if in_teams else None,
                 intro="Each student's team is shown here; change it on the student's page." if in_teams else "",
                 extra_url=reverse("hackathon_login_details", args=[event.slug, "students"]) if can_send else None,
                 extra_label="Email login details",
                 danger_url=_url(event, "students_clear") if is_admin(request.user) and regs_exist else None,
                 danger_label=_clear_label(event),
                 bulk={"url": _url(event, "students_bulk"), "teams": teams_in_order(event) if can_edit and in_teams else None, "rooms": None,
                       "actions": ([("team", "Put in a team", "")] if can_edit and in_teams else [])
                                  + ([("remove", "Remove from this event", "Remove the N ticked people from this event?")] if can_edit else [])
                                  + ([("email", "Email login details", "Email new login details to the N ticked people?")] if can_send else [])})


def _clear_label(event) -> str:
    if event.is_hackathon:
        return "Remove all students and teams"
    return "Remove everyone and all teams" if event.has("teams") else "Remove everyone"


class TeamChoiceForm(forms.Form):
    team = forms.ModelChoiceField(queryset=Team.objects.none(), required=False, empty_label="Not in a team")

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["team"].queryset = Team.objects.filter(event=event)


def _team_choice(request, event, current=None) -> list:
    """The box for someone's team, in a list, or an empty list at an event without teams."""
    return [_style(TeamChoiceForm(request.POST or None, event=event, initial={"team": current}, prefix="t"))] if event.has("teams") else []


def _set_team(registration, team):
    """Put the student in this team, or (team None) take them out of any team. A team is never made up for them."""
    if team is None:
        team_tools.leave(registration)
    else:
        team_tools.join(registration, team)


def _say_added(request, person, new_person):
    if new_person:
        messages.success(request, f"Added {person.display_name}.")
    else:
        messages.success(request, f"{person.display_name} was already on the portal, so that account was added here. "
                                  "Only blank details were filled in.")


def _say_already_here(request, person):
    messages.info(request, f"{person.display_name} is already in this event, so nobody was added. These are their details.")


@never_cache
@login_required
def student_add(request, slug):
    event = _hackathon(request, slug, "edit_teams")
    details = detail_fields.DetailsForm(request.POST or None, event=event, applies_to="student", prefix="d")
    in_a_team = _team_choice(request, event)
    if request.method == "POST" and all([form.is_valid() for form in (details, *in_a_team)]):
        try:
            with transaction.atomic():
                added = add_person(event, details.who(), source=Registration.Source.IMPORT, by=request.user, tell=True)
                details.save_extra(added.registration.person)
                if added.new_here:
                    for form in in_a_team:
                        _set_team(added.registration, form.cleaned_data["team"])
        except (RegistrationError, team_tools.TeamError) as exc:
            details.add_error(None, capfirst(str(exc)))
        else:
            person = added.registration.person
            if not added.new_here:
                _say_already_here(request, person)
                return redirect("hackathon_manage_student_edit", slug, added.registration.pk)
            _say_added(request, person, added.new_person)
            return redirect("hackathon_manage_students", slug)
    return _form(request, event, "students", "Add a student", [details, *in_a_team], back=_url(event, "students"))


@never_cache
@login_required
def student_edit(request, slug, pk):
    event = _hackathon(request, slug, "edit_teams")
    registration = get_object_or_404(_student_regs(event), pk=pk)
    person = registration.person
    details = detail_fields.DetailsForm(request.POST or None, event=event, applies_to="student", person=person,
                                        by_admin=is_admin(request.user), prefix="d")
    current = registration.team_membership.team if hasattr(registration, "team_membership") else None
    in_a_team = _team_choice(request, event, current)
    if request.method == "POST" and all([form.is_valid() for form in (details, *in_a_team)]):
        try:
            with transaction.atomic():
                details.save_to(person)
                for form in in_a_team:
                    _set_team(registration, form.cleaned_data["team"])
        except ValidationError as exc:
            details.add_error(None, exc)
        except team_tools.TeamError as exc:
            details.add_error(None, str(exc))
        except IntegrityError:
            details.add_error(None, detail_fields.CLASH)
        else:
            messages.success(request, f"Saved {person.display_name}.")
            return redirect("hackathon_manage_students", slug)
    return _form(request, event, "students", f"Edit {person.display_name}", [details, *in_a_team], back=_url(event, "students"),
                 delete_url=_url(event, "student_remove", registration.pk), delete_label="Remove from this event")


@login_required
@require_POST
def student_remove(request, slug, pk):
    event = _hackathon(request, slug, "edit_teams")
    registration = get_object_or_404(_student_regs(event), pk=pk)
    try:
        cancel(registration, by=request.user)
    except RegistrationError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{registration.person.display_name} is no longer registered.")
    return redirect("hackathon_manage_students", slug)


CLEAR_WORD = "REMOVE ALL"


@never_cache
@login_required
def students_clear(request, slug):
    """Admins only: wipe everyone who takes part in this event, and every team, after typing a phrase."""
    from . import bulk

    event = event_for(request.user, slug)
    if not is_admin(request.user):
        raise PermissionDenied
    _, back = _list_of(event, "students")
    if request.method == "POST":
        if request.POST.get("confirm", "").strip().upper() != CLEAR_WORD:
            messages.error(request, f"Nothing was removed. Type {CLEAR_WORD} exactly to confirm.")
        else:
            done = bulk.clear_students_and_teams(event)
            if event.is_hackathon:
                messages.success(request, f"Removed {done['students']} students, {done['teams']} teams, {done['marks']} marks and "
                                          f"{done['allocations']} judging allocations. Faculty, rounds and the rubric were kept.")
            else:
                messages.success(request, "Everyone was removed." if not event.has("teams") else "Everyone was removed, and every team.")
            return redirect(back)
    return render(request, "hackathon/clear_students.html", _ctx(
        request, event, "students", title=_clear_label(event), back=back,
        counts=bulk.clear_counts(event), word=CLEAR_WORD,
    ))


# --- Teams --------------------------------------------------------------------------------


class TeamForm(forms.ModelForm):
    class Meta:
        model = Team
        fields = ["number", "name", "project_title", "project_description", "category", "room", "mentor", "mentor_name"]
        widgets = {"project_description": forms.Textarea(attrs={"rows": 3})}
        labels = {"mentor": "Mentor (a faculty member of this event)", "mentor_name": "Or a mentor without an account"}
        help_texts = {"number": "Each team has its own. Leave it empty when your teams have no numbers."}

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.event = event
        if event.has("rooms"):
            self.fields["room"].queryset = Room.objects.filter(event=event)
        else:
            del self.fields["room"]
        if event.has("mentors"):
            self.fields["mentor"].queryset = Person.objects.filter(pk__in=event.jobs.faculty().values("person")).order_by("full_name")
            self.fields["mentor"].help_text = ("This gives them the mentor's job, and they can never be allocated to judge this team. "
                                               "Someone who isn't in the list is added under Who does what first.")
        else:
            del self.fields["mentor"], self.fields["mentor_name"]

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        clash = Team.objects.filter(event=self.instance.event, name__iexact=name).exclude(pk=self.instance.pk)
        if clash.exists():
            raise ValidationError("Another team already has this name.")
        return name

    def clean_number(self):
        from .models import clean_team_number

        number = clean_team_number(self.cleaned_data.get("number"))
        if number and Team.objects.filter(event=self.instance.event, number=number).exclude(pk=self.instance.pk).exists():
            raise ValidationError("Another team already has this number.")
        return number


@never_cache
@login_required
def teams(request, slug):
    event = event_for(request.user, slug, block="teams")
    can_edit = can(request.user, "edit_teams", event)
    low, high = team_tools.size_limits(event)
    rows = []
    from .models import team_number_order

    team_list = sorted(Team.objects.filter(event=event).select_related("room", "mentor").prefetch_related("members__registration__person"),
                       key=team_number_order)
    for t in team_list:
        members = ", ".join(("★ " if m.is_leader else "") + m.registration.person.display_name for m in t.members.all())
        rows.append({"team": t, "members": members or "no members yet", "size": len(t.members.all()),
                     "edit": _url(event, "team_edit", t.pk) if can_edit else None})
    return render(request, "hackathon/teams.html", _ctx(
        request, event, "teams", title="Teams", rows=rows, can_edit=can_edit, low=low, high=high,
        free=list(team_tools.not_in_a_team(event)), teams_for_choice=[(r["team"], r["size"]) for r in rows],
        locked_reason=team_tools.locked_reason(event),
        bulk={"url": _url(event, "teams_bulk"), "teams": None, "rooms": list(Room.objects.filter(event=event)) if event.has("rooms") else None,
              "actions": ([("room", "Move to a room", "")] if event.has("rooms") else [])
                         + [("delete", "Delete", "Delete the N ticked teams? Their members go to Not in a team.")]} if can_edit else None,
        add_url=_url(event, "team_add") if can_edit else None,
        import_url=(reverse("hackathon_import_start", args=[event.slug]) + "?kind=teams")
        if event.has("excel") and can(request.user, "import", event) else None,
    ))


@never_cache
@login_required
def add_to_team(request, slug):
    """Students who are not in a team: into an existing team or a new one (ticked on the Teams tab, or one at a time)."""
    event = event_for(request.user, slug, "edit_teams", "teams")
    source = request.POST if request.method == "POST" else request.GET
    chosen = {int(x) for x in source.getlist("r") if str(x).isdigit()}
    regs = [r for r in team_tools.not_in_a_team(event) if r.pk in chosen]
    back = request.POST.get("back") or ""
    if request.method == "POST":
        team = Team.objects.filter(event=event, pk=request.POST.get("team")).first() if request.POST.get("team") else None
        try:
            team = team_tools.add_to_team(event, regs, team=team, new_name=request.POST.get("new_name", ""))
        except team_tools.TeamError as exc:
            messages.error(request, str(exc))
            if back == "one" and regs:
                return redirect(reverse("hackathon_add_to_team", args=[slug]) + "?" + "&".join(f"r={r.pk}" for r in regs))
            return redirect(reverse("hackathon_manage_teams", args=[slug]) + "#not-in-a-team")
        names = ", ".join(r.person.display_name for r in regs)
        messages.success(request, f"Added {names} to {team.name}.")
        return redirect(reverse("hackathon_manage_teams", args=[slug]) + "#not-in-a-team")
    if not regs:
        messages.info(request, "Those students are already in teams.")
        return redirect("hackathon_manage_teams", slug)
    low, high = team_tools.size_limits(event)
    teams_ = Team.objects.filter(event=event).annotate(size=Count("members"))
    return render(request, "hackathon/add_to_team.html", _ctx(
        request, event, "teams", regs=regs, teams_for_choice=[(t, t.size) for t in teams_], low=low, high=high,
    ))


@login_required
@require_POST
def teams_lock(request, slug):
    """Admins: whether students can form their own teams. Off locks teams for students; it also locks by itself
    once faculty are allocated."""
    event = event_for(request.user, slug, block="teams")
    if not is_admin(request.user):
        raise PermissionDenied
    event.students_form_teams = request.POST.get("open") == "1"
    event.save(update_fields=["students_form_teams"])
    messages.success(request, "Students can form their own teams again." if event.students_form_teams
                     else "Teams are locked: students can no longer create teams or change their members.")
    return redirect("hackathon_manage_teams", slug)


@never_cache
@login_required
def one_person_teams(request, slug):
    """Admins: move one-person teams named after their member (made up by older imports) to Not in a team.
    Shows what would happen first; teams with allocations, marks or attendance are kept and listed."""
    event = event_for(request.user, slug, block="teams")
    if not is_admin(request.user):
        raise PermissionDenied
    if request.method == "POST":
        if not request.POST.get("confirm"):
            messages.error(request, "Tick the box to confirm.")
            return redirect("hackathon_one_person_teams", slug)
        moved, kept = team_tools.dissolve_made_up_teams(event)
        messages.success(request, f"{moved} student{'s' if moved != 1 else ''} moved to Not in a team; their made-up teams were deleted."
                         + (f" {len(kept)} team{'s' if len(kept) != 1 else ''} kept (allocations, marks or attendance)." if kept else ""))
        return redirect(reverse("hackathon_manage_teams", args=[slug]) + "#not-in-a-team")
    move, kept = team_tools.made_up_teams(event)
    return render(request, "hackathon/one_person_teams.html", _ctx(request, event, "teams", move=move, kept=kept))


@never_cache
@login_required
def team_edit(request, slug, pk=None):
    event = event_for(request.user, slug, "edit_teams", "teams")
    team = get_object_or_404(Team, pk=pk, event=event) if pk else None
    form = _style(TeamForm(request.POST or None, instance=team, event=event))
    old_room = team.room if team else None
    if request.method == "POST" and request.POST.get("member_action"):
        return _team_members(request, event, team)
    if request.method == "POST" and form.is_valid():
        new = form.save(commit=False)
        problems = room_tools.move_problems(Team.objects.get(pk=team.pk), new.room) if team and new.room and new.room != old_room else []
        if problems:
            for p in problems:
                form.add_error("room", p)
            return _form(request, event, "teams", f"Edit {team.name}", [form], back=_url(event, "teams"),
                         delete_url=_url(event, "team_delete", team.pk), extra_template="hackathon/_team_members.html",
                         team=team, members=list(team.members.select_related("registration__person")),
                         free=_student_regs(event).filter(team_membership__isnull=True))
        try:
            with transaction.atomic():
                new.save()
                if event.has("mentors"):
                    services.set_mentor(new, new.mentor, new.mentor_name, by=request.user)
        except IntegrityError:
            form.add_error("name", "Another team already has this name or number.")
            return _form(request, event, "teams", f"Edit {team.name}" if team else "Add a team", [form], back=_url(event, "teams"))
        if new.mentor_id and new.assignments.filter(faculty__person_id=new.mentor_id).exists():
            messages.warning(request, f"{new.mentor} mentors this team but is allocated to judge it. Remove that allocation.")
        messages.success(request, f"Saved {new.name}.")
        return redirect("hackathon_manage_team_edit", slug, new.pk)
    members, free = [], []
    if team:
        members = list(team.members.select_related("registration__person"))
        free = _student_regs(event).filter(team_membership__isnull=True)
    return _form(request, event, "teams", f"Edit {team.name}" if team else "Add a team", [form], back=_url(event, "teams"),
                 delete_url=_url(event, "team_delete", team.pk) if team else None, extra_template="hackathon/_team_members.html",
                 team=team, members=members, free=free)


def _team_members(request, event, team):
    if request.POST["member_action"] == "add":
        registration = get_object_or_404(_student_regs(event), pk=request.POST.get("registration"))
        _set_team(registration, team)
        messages.success(request, f"{registration.person.display_name} added.")
        return redirect("hackathon_manage_team_edit", event.slug, team.pk)
    member = team.members.filter(pk=request.POST.get("member")).select_related("team", "registration__person").first()
    if member is None:
        messages.info(request, "They aren't in this team any more.")
    elif request.POST["member_action"] == "leader":
        team_tools.make_leader(member)
        messages.success(request, f"{member.registration.person.display_name} is now the team leader.")
    else:
        team_tools.leave(member.registration)
        messages.success(request, "Member removed from the team.")
    return redirect("hackathon_manage_team_edit", event.slug, team.pk)


@login_required
@require_POST
def team_delete(request, slug, pk):
    event = event_for(request.user, slug, "edit_teams", "teams")
    team = get_object_or_404(Team, pk=pk, event=event)
    if team.assignments.exists():
        messages.error(request, f"{team.name} has faculty allocated. Remove those allocations first.")
        return redirect("hackathon_manage_team_edit", slug, pk)
    team.delete()
    messages.success(request, "Team deleted. Its members are now without a team.")
    return redirect("hackathon_manage_teams", slug)


# --- Rooms ---------------------------------------------------------------------------------


class RoomForm(forms.ModelForm):
    class Meta:
        model = Room
        fields = ["name", "capacity"]

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.event = event

    def clean_name(self):
        from .models import clean_room_code, parse_room_code

        name = clean_room_code(self.cleaned_data["name"])
        if not parse_room_code(name):
            raise ValidationError("Use a room number like L502: the block letters, then the floor, then the two-digit room.")
        if Room.objects.filter(event=self.instance.event, name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise ValidationError(f"There is already a room {name} in this event.")
        return name


@never_cache
@login_required
def rooms(request, slug):
    event = event_for(request.user, slug, block="rooms")
    can_edit = can(request.user, "edit_teams", event)
    rows = [
        ([r.name, f"{r.n} / {r.capacity}" if r.capacity else f"{r.n} / no max set"], _url(event, "room_edit", r.pk) if can_edit else None)
        for r in Room.objects.filter(event=event).annotate(n=Count("teams")).order_by("block", "floor", "name")
    ]
    return _list(request, event, "rooms", "Rooms", ["Room", "Teams / max capacity"], rows,
                 add_url=_url(event, "room_add") if can_edit else None, add_label="Add a room",
                 intro="Give each room's number (like L502: block L, floor 5, room 02) and how many teams fit. "
                       "Rooms can also come from Excel, with a room number column and a capacity column.")


@never_cache
@login_required
def room_edit(request, slug, pk=None):
    event = event_for(request.user, slug, "edit_teams", "rooms")
    room = get_object_or_404(Room, pk=pk, event=event) if pk else None
    form = _style(RoomForm(request.POST or None, instance=room, event=event))
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                form.save()
        except IntegrityError:
            form.add_error("name", "There is already a room with this number in this event.")
        else:
            messages.success(request, "Room saved.")
            return redirect("hackathon_manage_rooms", slug)
    return _form(request, event, "rooms", f"Edit {room.name}" if room else "Add a room", [form], back=_url(event, "rooms"),
                 delete_url=_url(event, "room_delete", room.pk) if room else None)


@login_required
@require_POST
def room_delete(request, slug, pk):
    event = event_for(request.user, slug, "edit_teams", "rooms")
    room = get_object_or_404(Room, pk=pk, event=event)
    if Assignment.objects.filter(team__room=room).exists():
        messages.error(request, f"Faculty are allocated to teams in {room.name}. Move the teams or remove the allocations first.")
        return redirect("hackathon_manage_room_edit", slug, pk)
    try:
        with transaction.atomic():
            clear_room(room)
            room.delete()
    except AttendanceError as why:
        messages.error(request, str(why))
        return redirect("hackathon_manage_room_edit", slug, pk)
    messages.success(request, "Room deleted. Its teams now have no room.")
    return redirect("hackathon_manage_rooms", slug)


# --- Faculty -----------------------------------------------------------------------------


@never_cache
@login_required
def faculty(request, slug):
    """A hackathon's judges. At other events they are on the page Who does what."""
    event = event_for(request.user, slug, block="judges")
    if not event.is_hackathon:
        return redirect("event_people", slug)
    defs = [d for d in detail_fields.ensure_fields(event, "faculty") if not d.builtin]
    can_edit = can(request.user, "add_judges", event)
    details = {d.person_id: d.values for d in event.person_details.all()}
    rows = []
    roles = list(event.jobs.judges().select_related("person").annotate(n=Count("assignments")).order_by("person__full_name"))
    can_send = can_send_logins(request.user, event, "faculty")
    states = login_states([f.person for f in roles]) if can_send else {}
    sendable = {p.pk for p in login_people(request.user, event, "faculty")[0]} if can_send else set()
    for f in roles:
        p, vals = f.person, details.get(f.person_id, {})
        rows.append((
            [p.display_name + ("" if f.is_active else " (off)"), p.email or "", p.employee_id, p.branch, f.n]
            + [detail_fields.display(d, vals.get(d.key)) for d in defs] + ([_state_cell(states[p.pk])] if can_send else []),
            _url(event, "faculty_edit", f.pk) if can_edit else None,
            None,
            _send_button(request, event, "faculty", p, states.get(p.pk)) if p.pk in sendable else None,
            f.pk,
        ))
    return _list(request, event, "faculty", "Faculty",
                 ["Name", "Email", "Employee ID", "Department", "Teams to judge"] + [d.label for d in defs] + (["Login details"] if can_send else []),
                 rows, add_url=_url(event, "faculty_add") if can_edit else None, add_label="Add a faculty member", import_kind="faculty",
                 extra_url=reverse("hackathon_login_details", args=[event.slug, "faculty"]) if can_send else None,
                 extra_label="Email login details",
                 bulk={"url": _url(event, "faculty_bulk"), "teams": None, "rooms": None,
                       "actions": ([("remove", "Remove from this event", "Remove the N ticked faculty? Anyone with allocations is switched off instead.")]
                                   if can_edit else [])
                                  + ([("email", "Email login details", "Email new login details to the N ticked faculty?")] if can_send else [])})


# --- Login details by email (temporary passwords) -------------------------------------------------

# Who they can go to: {part of the address: ("3 ...", what the email calls them)}
LOGINS_FOR = {
    "faculty": ("faculty member(s)", "faculty"),
    "students": ("student(s)", "student"),
    "people": ("organiser(s), volunteer(s) and mentor(s)", "staff"),
}


def _list_of(event, who) -> tuple[str, str]:
    """(the title of the page that lists these people, its address). A hackathon has one for its faculty; at other events the
    judges are with everyone else who has a job."""
    if who == "students":
        return ("Students", _url(event, "students")) if event.is_hackathon else ("People", reverse("participants", args=[event.slug]))
    if who == "faculty" and event.is_hackathon:
        return "Faculty", _url(event, "faculty")
    return "Who does what", reverse("event_people", args=[event.slug])


def can_send_logins(user, event, who) -> bool:
    """At events with teams. Faculty: admins, or organisers given "Make faculty passwords". Everyone else: admins only."""
    if not event.has("teams") or who not in LOGINS_FOR:
        return False
    return can(user, "make_logins", event) if who == "faculty" else is_admin(user)


def login_people(user, event, who):
    """(people this user may send login details to, [(person, why not)])."""
    if who == "faculty":
        people = [f.person for f in event.jobs.judges().active().select_related("person")
                  .order_by("person__full_name")]
    elif who == "people":
        jobs = event.jobs.active().exclude(job=EventJob.Job.JUDGE)
        people = list(Person.objects.filter(pk__in=jobs.values("person")).order_by("full_name"))
    else:
        people = [r.person for r in _student_regs(event)]
    left_out = own_password_only(people, user)
    return [p for p in people if p.pk not in left_out], [(p, left_out[p.pk]) for p in people if p.pk in left_out]


def _state_cell(state):
    times = f" ({state.times_sent} times)" if state.times_sent > 1 else ""
    return state.label + times


def _send_button(request, event, who, person, state):
    if state is None or not person.email:
        return None
    confirm = ""
    if state.done:
        confirm = (f"{person.display_name} already has login details ({state.label.lower()}). "
                   "Email a new temporary password? The one they have now stops working.")
    return {"url": reverse("hackathon_login_details", args=[event.slug, who]), "person": person.pk,
            "label": "Email again" if state.done or state.times_sent else "Email login", "confirm": confirm}


@never_cache
@login_required
def login_details(request, slug, who):
    """Email login details: to everyone not sent yet, to everyone, or (from the list) to one person."""
    event = event_for(request.user, slug)
    if who not in LOGINS_FOR:
        raise Http404
    if not can_send_logins(request.user, event, who):
        raise PermissionDenied
    people, skipped = login_people(request.user, event, who)
    states = login_states(people)
    noun, role = LOGINS_FOR[who]
    title, back = _list_of(event, who)
    if request.method == "POST":
        if request.POST.get("person"):
            targets = [p for p in people if str(p.pk) == request.POST["person"]]
            if not targets:
                raise Http404
        elif request.POST.get("scope") == "remaining":
            targets = [p for p in people if p.email and not states[p.pk].done]
        elif request.POST.get("scope") == "all":
            targets = [p for p in people if p.email]
        else:
            raise Http404
        sent = sum(send_login_details(p, event=event, role=role) for p in targets)
        if sent:
            messages.success(request, f"Login details emailed to {sent} {noun}. Each has a new temporary password, "
                                      "valid for a week; they choose their own at first sign-in.")
        if len(targets) - sent:
            messages.info(request, f"{len(targets) - sent} not sent again: their login details went out a moment ago.")
        if not targets:
            messages.info(request, "Nobody to send to.")
        return redirect(back)
    emailable = [p for p in people if p.email]
    remaining = [p for p in emailable if not states[p.pk].done]
    rows = [(p, states[p.pk]) for p in people]
    return render(request, "hackathon/login_details.html", _ctx(
        request, event, who, title=title, back=back, noun=noun, rows=rows, skipped=skipped, emailable=emailable, remaining=remaining,
        already=[(p, states[p.pk]) for p in emailable if states[p.pk].done],
        own_password=sum(1 for p in emailable if states[p.pk].code == "own_password"),
        emailed_before=sum(1 for p in emailable if states[p.pk].code in ("sent", "queued")),
        temp_only=sum(1 for p in remaining if states[p.pk].code == "temp_only"),
        failed=sum(1 for p in remaining if states[p.pk].code == "failed"),
        no_email=[p for p in people if not p.email], days=TEMP_PASSWORD_DAYS,
    ))


class FacultyActiveForm(forms.Form):
    is_active = forms.BooleanField(label="Can judge at this event", required=False, initial=True)


@never_cache
@login_required
def faculty_add(request, slug):
    event = event_for(request.user, slug, "add_judges", "judges")
    details = detail_fields.DetailsForm(request.POST or None, event=event, applies_to="faculty", prefix="d")
    active = _style(FacultyActiveForm(request.POST or None, initial={"is_active": True}, prefix="a"))
    if request.method == "POST" and details.is_valid() and active.is_valid():
        try:
            with transaction.atomic():
                found = details.find_or_add()
                role, created = give_job(event, found.person, EventJob.Job.JUDGE, by=request.user)
                if created:
                    change_job(role, is_active=active.cleaned_data["is_active"])
        except ValidationError as exc:
            details.add_error(None, exc)
        else:
            if not created:
                _say_already_here(request, found.person)
                return redirect("hackathon_manage_faculty_edit", slug, role.pk)
            _say_added(request, found.person, found.created)
            return redirect("hackathon_manage_faculty", slug)
    return _form(request, event, "faculty", "Add a faculty member", [details, active], back=_url(event, "faculty"))


@never_cache
@login_required
def faculty_edit(request, slug, pk):
    event = event_for(request.user, slug, "add_judges", "judges")
    role = get_object_or_404(event.jobs.judges(), pk=pk)
    person = role.person
    details = detail_fields.DetailsForm(request.POST or None, event=event, applies_to="faculty", person=person,
                                        by_admin=is_admin(request.user), prefix="d")
    active = _style(FacultyActiveForm(request.POST or None, initial={"is_active": role.is_active}, prefix="a"))
    if request.method == "POST" and details.is_valid() and active.is_valid():
        try:
            with transaction.atomic():
                details.save_to(person)
                change_job(role, is_active=active.cleaned_data["is_active"])
        except ValidationError as exc:
            details.add_error(None, exc)
        except IntegrityError:
            details.add_error(None, detail_fields.CLASH)
        else:
            messages.success(request, f"Saved {person.display_name}.")
            return redirect("hackathon_manage_faculty", slug)
    return _form(request, event, "faculty", f"Edit {person.display_name}", [details, active], back=_url(event, "faculty"),
                 delete_url=_url(event, "faculty_remove", role.pk), delete_label="Remove from this event")


@login_required
@require_POST
def faculty_remove(request, slug, pk):
    event = event_for(request.user, slug, "add_judges", "judges")
    role = get_object_or_404(event.jobs.judges(), pk=pk)
    if role.assignments.exists():
        change_job(role, is_active=False)
        messages.warning(request, f"{role} has allocations, so they were switched off instead of removed.")
    else:
        remove_job(role)
        messages.success(request, "Removed from this event's faculty.")
    return redirect("hackathon_manage_faculty", slug)


# --- Rounds and rubric -----------------------------------------------------------------------


RUBRIC_FIELDS = ["focus", "suggested_questions", "total_marks", "weight", "min_total", "key_criterion", "key_min_band",
                 "allow_override", "prompts_text"]


class RoundForm(forms.ModelForm):
    prompts_text = forms.CharField(label="Comment prompts (one per line)", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    key_min_band = forms.ChoiceField(label="Key criterion at least", required=False)

    class Meta:
        model = Round
        fields = ["name", "position", "opens_at", "closes_at", "release_marks_at", "focus", "suggested_questions",
                  "total_marks", "weight", "min_total", "key_criterion", "key_min_band", "allow_override"]
        widgets = {
            "opens_at": MomentInput,
            "closes_at": MomentInput,
            "release_marks_at": MomentInput,
            "focus": forms.Textarea(attrs={"rows": 2}),
            "suggested_questions": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, event, **kwargs):
        from . import rubric

        super().__init__(*args, **kwargs)
        self.instance.event = event
        self.fields["key_criterion"].queryset = self.instance.criteria.all() if self.instance.pk else Criterion.objects.none()
        self.fields["key_min_band"].choices = [("", "—")] + [(b["name"], b["name"]) for b in rubric.bands(event)]
        self.fields["prompts_text"].initial = "\n".join(rubric.prompts(self.instance))
        self.fields["total_marks"].required = False

    def clean_total_marks(self):
        return self.cleaned_data.get("total_marks") or 100

    def clean(self):
        cleaned = super().clean()
        opens, closes = cleaned.get("opens_at"), cleaned.get("closes_at")
        if opens and closes and closes <= opens:
            self.add_error("closes_at", "Must be after it opens.")
        position = cleaned.get("position")
        if position and Round.objects.filter(event=self.instance.event, position=position).exclude(pk=self.instance.pk).exists():
            self.add_error("position", "Another round already has this number.")
        if cleaned.get("key_criterion") and not cleaned.get("key_min_band"):
            self.add_error("key_min_band", "Choose the band the key criterion must reach.")
        return cleaned

    def save(self, commit=True):
        round_ = super().save(commit=False)
        if "prompts_text" in self.cleaned_data and not self.fields["prompts_text"].disabled:
            round_.comment_prompts = [p.strip() for p in self.cleaned_data["prompts_text"].splitlines() if p.strip()]
        if commit:
            round_.save()
        return round_


class CriterionForm(forms.ModelForm):
    class Meta:
        model = Criterion
        fields = ["position", "label", "tag", "max_marks", "strong_text", "weak_text", "description"]
        widgets = {"strong_text": forms.Textarea(attrs={"rows": 2}), "weak_text": forms.Textarea(attrs={"rows": 2})}
        labels = {"description": "Guidance"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # An empty extra row must count as unchanged, so the order has no starting value.
        self.fields["position"].required = False
        self.fields["position"].initial = None if not self.instance.pk else self.instance.position

    def clean_position(self):
        return self.cleaned_data.get("position") or 0


CriterionFormSet = inlineformset_factory(
    Round, Criterion, form=CriterionForm, formset=BaseCriterionFormSet, extra=2, can_delete=True,
)


@never_cache
@login_required
def rounds(request, slug):
    event = event_for(request.user, slug, block="judges")
    if not event.is_hackathon:
        return judging_views.rounds(request, event)
    can_edit = can(request.user, "edit_rounds", event)
    rows = [
        ([r.name, r.opens_at and r.opens_at.strftime("%d %b, %H:%M") or "—", r.closes_at and r.closes_at.strftime("%d %b, %H:%M") or "—",
          r.state, ", ".join(f"{c.label} /{c.max_marks.normalize():f}" for c in r.criteria.all()) or "no rubric yet"],
         _url(event, "round_edit", r.pk) if can_edit else None)
        for r in Round.objects.filter(event=event).prefetch_related("criteria")
    ]
    return _list(request, event, "rounds", "Rounds and rubric", ["Round", "Opens", "Closes", "State", "Rubric"], rows,
                 add_url=_url(event, "round_add") if can_edit else None, add_label="Add a round",
                 intro="Each round's criteria, descriptors and advancement rule are on its page. Bands, red flags, weights and recommendations: "
                       + ("see Rubric settings." if not can(request.user, "manage_fields", event) else "use the Rubric settings button."),
                 extra_url=reverse("hackathon_rubric_settings", args=[event.slug]) if can(request.user, "manage_fields", event) else None,
                 extra_label="Rubric settings")


@never_cache
@login_required
def round_edit(request, slug, pk=None):
    """A round: its times, and (with the fields switch) its rubric. The rubric locks once marks exist."""
    from . import rubric

    event = event_for(request.user, slug, "edit_rounds", "judges")
    if not event.is_hackathon:
        return judging_views.round_page(request, event, pk)
    round_ = get_object_or_404(Round, pk=pk, event=event) if pk else None
    if request.method == "POST" and request.POST.get("action") == "unlock" and round_:
        if not is_admin(request.user):
            raise PermissionDenied
        if request.POST.get("confirm") != "1":
            messages.error(request, "Tick the box to confirm unlocking a rubric that already has marks.")
        else:
            round_.rubric_unlocked = True
            round_.save(update_fields=["rubric_unlocked"])
            messages.warning(request, f"The rubric for {round_.name} is unlocked. Changing it changes how existing marks read.")
        return redirect("hackathon_manage_round_edit", slug, pk)
    can_rubric = can(request.user, "manage_fields", event)
    locked = bool(round_ and rubric.is_locked(round_))
    form = _style(RoundForm(request.POST or None, instance=round_, event=event,
                            initial=None if round_ else {"position": (event.rounds.count() + 1)}))
    if not can(request.user, "publish", event):
        form.fields["release_marks_at"].disabled = True
        form.fields["release_marks_at"].help_text = "Only people who can publish results set this."
    if not can_rubric or locked:
        for name in RUBRIC_FIELDS:
            form.fields[name].disabled = True
    formset = CriterionFormSet(request.POST if request.method == "POST" and can_rubric and not locked else None,
                               instance=round_ or Round(event=event), prefix="c")
    for f in formset.forms:
        _style(f)
        if not can_rubric or locked:
            for field in f.fields.values():
                field.disabled = True
    formset_ok = not (request.method == "POST" and can_rubric and not locked) or formset.is_valid()
    if request.method == "POST" and form.is_valid() and formset_ok:
        try:
            with transaction.atomic():
                saved = form.save()
                if can_rubric and not locked:
                    formset.instance = saved
                    formset.save()
        except IntegrityError:
            form.add_error("position", "Another round already has this number.")
        else:
            messages.success(request, f"Saved {saved.name}.")
            for problem in (rubric.total_problem(saved), rubric.weights_problem(event)):
                if problem:
                    messages.warning(request, problem)
            return redirect("hackathon_manage_rounds", slug)
    return _form(request, event, "rounds", f"Edit {round_.name}" if round_ else "Add a round", [form], back=_url(event, "rounds"),
                 delete_url=_url(event, "round_delete", round_.pk) if round_ else None, extra_template="hackathon/_criteria.html",
                 formset=formset, locked=locked, can_rubric=can_rubric, round_obj=round_,
                 round_total=round_.total_marks if round_ else 100)


@login_required
@require_POST
def round_delete(request, slug, pk):
    event = event_for(request.user, slug, "edit_rounds", "judges")
    round_ = get_object_or_404(Round, pk=pk, event=event)
    if round_.assignments.exists():
        messages.error(request, "Faculty are allocated in this round. Remove the allocations first.")
        return redirect("hackathon_manage_round_edit", slug, pk)
    round_.delete()
    messages.success(request, "Round deleted.")
    return redirect("hackathon_manage_rounds", slug)


# --- Allocations -------------------------------------------------------------------------------


@never_cache
@login_required
def allocations(request, slug):
    event = event_for(request.user, slug, block="judges")
    if not event.has("rooms"):
        return judging_views.who_marks(request, event)
    can_edit = can(request.user, "edit_allocations", event)
    rows = [
        ([a.round.name, a.team.room.name if a.team.room else "—", a.faculty.person.display_name, a.team.name, a.get_source_display(),
          "Submitted" if a.submitted_at else ("Has marks" if a.n else "No marks yet")],
         None, _url(event, "allocation_delete", a.pk) if can_edit else None)
        for a in Assignment.objects.filter(round__event=event).select_related("round", "team__room", "faculty__person")
        .annotate(n=Count("scores")).order_by("round__position", "team__room__name", "faculty__person__full_name", "team__name")
    ]
    extra = {}
    if can_edit:
        from .models import team_number_order

        by_room = {}
        for team in sorted(Team.objects.filter(event=event).select_related("room"), key=team_number_order):
            by_room.setdefault(team.room, []).append(team)
        from .day_views import RandomForm

        extra = {"top_template": "hackathon/_allocate_teams.html", "alloc_rounds": list(Round.objects.filter(event=event)),
                 "random_form": RandomForm(event=event, initial={"every_round": True, "round": Round.objects.filter(event=event).first()}),
                 "alloc_faculty": list(event.jobs.judges().active().select_related("person")),
                 "alloc_rooms": sorted(by_room.items(), key=lambda kv: (kv[0] is None, kv[0].name if kv[0] else ""))}
    return _list(request, event, "allocations", "Allocations", ["Round", "Room", "Faculty", "Team", "How", "Marks"], rows,
                 intro="Allocate automatically (juries, and how many teams each), or pick faculty and their teams yourself. "
                       "Remove single allocations in the list below.",
                 danger_url=_url(event, "allocations_clear") if can_edit and rows else None,
                 danger_label="Remove all allocations",
                 **extra)


@never_cache
@login_required
def allocations_clear(request, slug):
    """Remove (reset) every allocation of the event, after typing a phrase."""
    from . import bulk

    event = event_for(request.user, slug, "edit_allocations", "judges")
    can_marks = can(request.user, "change_marks", event)
    back = _url(event, "allocations")
    if request.method == "POST":
        if request.POST.get("confirm", "").strip().upper() != CLEAR_WORD:
            messages.error(request, f"Nothing was removed. Type {CLEAR_WORD} exactly to confirm.")
        else:
            include = can_marks and request.POST.get("include_marked") == "1"
            done = bulk.clear_allocations(event, include_marked=include)
            text = f"{done['removed']} allocation{'s' if done['removed'] != 1 else ''} removed."
            if done["total"] - done["removed"]:
                text += f" {done['total'] - done['removed']} with marks were kept."
            messages.success(request, text)
            return redirect(back)
    return render(request, "hackathon/clear_allocations.html", _ctx(
        request, event, "allocations", title="Remove all allocations", back=back,
        counts=bulk.allocation_counts(event), can_marks=can_marks, word=CLEAR_WORD,
    ))


@login_required
@require_POST
def allocate_teams(request, slug):
    """A jury panel: every ticked faculty member judges every ticked team (all in one room) in the chosen round."""
    event = event_for(request.user, slug, "edit_allocations", "judges")
    round_ = Round.objects.filter(event=event, pk=request.POST.get("round")).first() if request.POST.get("round", "").isdigit() else None
    faculty_ids = [int(x) for x in request.POST.getlist("faculty") if x.isdigit()]
    team_ids = [int(x) for x in request.POST.getlist("teams") if x.isdigit()]
    faculty_list = list(event.jobs.judges().active().filter(pk__in=faculty_ids).select_related("person"))
    teams = list(Team.objects.filter(event=event, pk__in=team_ids).select_related("room"))
    every_round = request.POST.get("rounds") == "all"
    if round_ is None and not every_round:
        messages.error(request, "Choose a round.")
        return redirect("hackathon_manage_allocations", slug)
    rounds = list(Round.objects.filter(event=event)) if every_round else [round_]
    made, notes = 0, []
    try:
        with transaction.atomic():  # every round or none
            for r in rounds:
                n, round_notes = services.allocate_teams(r, faculty_list, teams)
                made += n
                notes += [f"{r}: {note}" for note in round_notes] if every_round else round_notes
    except (services.AllocationError, ValidationError) as exc:
        text = " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
        messages.error(request, (f"Nothing was allocated. {text}" if every_round else text))
        return redirect("hackathon_manage_allocations", slug)
    where = "every round (the same jury and room)" if every_round else str(round_)
    messages.success(request, f"{made} allocation{'s' if made != 1 else ''} made in {where}: "
                              f"{len(faculty_list)} faculty × {len(teams)} team{'s' if len(teams) != 1 else ''}.")
    for note in notes:
        messages.warning(request, note)
    return redirect("hackathon_manage_allocations", slug)


@login_required
@require_POST
def allocation_delete(request, slug, pk):
    event = event_for(request.user, slug, "edit_allocations", "judges")
    a = get_object_or_404(Assignment, pk=pk, round__event=event)
    if a.scores.exists() and not can(request.user, "change_marks", event):
        messages.error(request, "This allocation has marks. Only someone allowed to change marks can remove it.")
    else:
        a.delete()
        messages.success(request, "Allocation removed.")
    return redirect("hackathon_manage_allocations", slug)


# --- Detail fields --------------------------------------------------------------------------------


class FieldForm(forms.ModelForm):
    choices_text = forms.CharField(label="Choices (one per line)", required=False, widget=forms.Textarea(attrs={"rows": 3}))

    class Meta:
        model = FieldDefinition
        fields = ["applies_to", "label", "kind", "required", "position"]

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.event = event
        self.fields["choices_text"].initial = "\n".join(self.instance.choices or [])
        if self.instance.builtin:
            for name in ("applies_to", "kind"):
                self.fields[name].disabled = True
            self.fields["choices_text"].disabled = True
            if self.instance.always_required:
                self.fields["required"].disabled = True
                self.fields["required"].help_text = "Name and email are always required."

    def clean(self):
        cleaned = super().clean()
        choices = [c.strip() for c in (cleaned.get("choices_text") or "").splitlines() if c.strip()]
        if cleaned.get("kind") == FieldDefinition.Kind.CHOICE and not self.instance.builtin and len(choices) < 2:
            self.add_error("choices_text", "Give at least two choices.")
        cleaned["choices"] = choices
        return cleaned

    def save(self, commit=True):
        defn = super().save(commit=False)
        if not defn.builtin:
            defn.choices = self.cleaned_data["choices"]
            if not defn.key:
                base = slugify(defn.label)[:40] or "field"
                key, n = base, 2
                while FieldDefinition.objects.filter(event=defn.event, applies_to=defn.applies_to, key=key).exists():
                    key, n = f"{base}-{n}", n + 1
                defn.key = key
        if defn.always_required:
            defn.required = True
        if commit:
            defn.save()
        return defn


@never_cache
@login_required
def fields_list(request, slug):
    event = event_for(request.user, slug, block="teams")
    can_edit = can(request.user, "manage_fields", event)
    rows = []
    for applies in ("student", "faculty"):
        for d in detail_fields.ensure_fields(event, applies):
            rows.append((
                [d.get_applies_to_display(), d.label, d.get_kind_display() + (f": {', '.join(d.choices)}" if d.choices else ""),
                 "Required" if (d.required or d.always_required) else "Optional", "Built-in" if d.builtin else "Custom"],
                _url(event, "field_edit", d.pk) if can_edit else None,
            ))
    return _list(request, event, "fields", "Student and faculty fields", ["For", "Field", "Type", "", "Kind"], rows,
                 add_url=_url(event, "field_add") if can_edit else None, add_label="Add a field",
                 intro="These fields appear on the student and faculty pages, in the Excel import's column matching, and in exports. Built-in fields are stored on the person's account.")


@never_cache
@login_required
def field_edit(request, slug, pk=None):
    event = event_for(request.user, slug, "manage_fields", "teams")
    defn = get_object_or_404(FieldDefinition, pk=pk, event=event) if pk else None
    form = _style(FieldForm(request.POST or None, instance=defn, event=event))
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                form.save()
        except IntegrityError:
            form.add_error("label", "Another field already has this name.")
        else:
            messages.success(request, "Field saved.")
            return redirect("hackathon_manage_fields", slug)
    return _form(request, event, "fields", f"Edit {defn.label}" if defn else "Add a field", [form], back=_url(event, "fields"),
                 delete_url=_url(event, "field_delete", defn.pk) if defn and not defn.builtin else None)


@login_required
@require_POST
def field_delete(request, slug, pk):
    event = event_for(request.user, slug, "manage_fields", "teams")
    defn = get_object_or_404(FieldDefinition, pk=pk, event=event, builtin="")
    defn.delete()
    messages.success(request, "Field deleted. Values already saved for it stay in the database.")
    return redirect("hackathon_manage_fields", slug)


# --- Rubric settings (per event) ----------------------------------------------------------


class RubricSettingsForm(forms.Form):
    guidance = forms.CharField(label="Guidance for faculty (shown at the top of every marksheet)", required=False,
                               widget=forms.Textarea(attrs={"rows": 3}))
    eliminate_teams = forms.BooleanField(
        label="Teams are eliminated between rounds", required=False,
        help_text="Off: every team goes through every round. On: after each round an admin confirms which teams go on, "
                  "using the round's advance rule.")
    bands_text = forms.CharField(label="Scoring bands (one per line: name and the lowest %, highest first)", widget=forms.Textarea(attrs={"rows": 4}))
    red_flags_text = forms.CharField(label="Red flags faculty can tick (one per line)", required=False, widget=forms.Textarea(attrs={"rows": 4}))
    self_score_max = forms.IntegerField(label="Student self-score out of", min_value=1, max_value=1000, required=False,
                                        help_text="Leave empty if faculty don't record a self-score.")
    recommendations_text = forms.CharField(label="Recommendations for the final round (one per line)", required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, rounds, **kwargs):
        super().__init__(*args, **kwargs)
        self.rounds = rounds
        for r in rounds:
            self.fields[f"w_{r.pk}"] = forms.DecimalField(label=f"Weight of {r.name}", min_value=0, max_value=1, decimal_places=2, max_digits=4)

    def clean_bands_text(self):
        import re

        bands = []
        for line in self.cleaned_data["bands_text"].splitlines():
            if not line.strip():
                continue
            m = re.match(r"^\s*(.+?)\s+(\d+(?:\.\d+)?)\s*%?\s*$", line)
            if not m:
                raise ValidationError(f"\"{line.strip()}\" should look like \"Strong 85\".")
            bands.append({"name": m.group(1), "min": float(m.group(2))})
        bands.sort(key=lambda b: -b["min"])
        if not bands or bands[-1]["min"] != 0:
            raise ValidationError("The lowest band must start at 0%.")
        return bands

    def clean(self):
        from decimal import Decimal

        cleaned = super().clean()
        weights = [cleaned.get(f"w_{r.pk}") for r in self.rounds]
        if self.rounds and None not in weights and abs(sum(weights, Decimal(0)) - 1) >= Decimal("0.005"):
            raise ValidationError(f"The round weights add up to {sum(weights, Decimal(0)).normalize():f}; they must add up to 1.")
        return cleaned


@never_cache
@login_required
def rubric_settings(request, slug):
    from . import rubric

    event = event_for(request.user, slug, "manage_fields", "judges")
    if not event.is_hackathon and "all" not in request.GET and request.POST.get("action") != "copy":
        return judging_views.sheet_settings(request, event)
    settings_row = rubric.settings_for(event)
    rounds = list(Round.objects.filter(event=event))
    if request.method == "POST" and request.POST.get("action") == "copy":
        source = get_object_or_404(events_to_copy_from(event, request.user), pk=request.POST.get("source"))
        made = rubric.copy_rubric(source, event)
        messages.success(request, f"Copied {made} round(s) and the rubric settings from {source.title}. Rounds that already have marks were left alone.")
        return redirect("hackathon_rubric_settings" if event.is_hackathon else "hackathon_manage_rounds", slug)
    initial = {
        "bands_text": "\n".join(f"{b['name']} {b['min']:g}" for b in rubric.bands(event)),
        "red_flags_text": "\n".join(settings_row.red_flags), "self_score_max": settings_row.self_score_max,
        "guidance": settings_row.guidance, "eliminate_teams": settings_row.eliminate_teams,
        "recommendations_text": "\n".join(settings_row.recommendations),
        **{f"w_{r.pk}": rubric.weight(r) for r in rounds},
    }
    form = _style(RubricSettingsForm(request.POST or None, rounds=rounds, initial=initial))
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        # Keep each band's meaning from the rubric file, and the top ends too while no band's start changed.
        old = {b["name"].lower(): b for b in settings_row.bands or []}
        same_starts = {(n, float(b.get("min", -1))) for n, b in old.items()} == {(b["name"].lower(), b["min"]) for b in d["bands_text"]}
        for b in d["bands_text"]:
            before = old.get(b["name"].lower(), {})
            if before.get("meaning"):
                b["meaning"] = before["meaning"]
            if same_starts and before.get("max") is not None:
                b["max"] = before["max"]
        settings_row.bands = d["bands_text"]
        settings_row.guidance = d["guidance"].strip()
        settings_row.eliminate_teams = d["eliminate_teams"]
        settings_row.red_flags = [x.strip() for x in d["red_flags_text"].splitlines() if x.strip()]
        settings_row.self_score_max = d["self_score_max"]
        settings_row.recommendations = [x.strip() for x in d["recommendations_text"].splitlines() if x.strip()]
        settings_row.save()
        for r in rounds:
            r.weight = d[f"w_{r.pk}"]
            r.save(update_fields=["weight"])
        messages.success(request, "Rubric settings saved.")
        return redirect("hackathon_rubric_settings", slug)
    return _form(request, event, "rounds", "Rubric settings", [form], back=_url(event, "rounds"),
                 extra_template="hackathon/_rubric_copy.html", others=events_to_copy_from(event, request.user))


@login_required
def rubric_download(request, slug):
    """This event's rubric as a .json file, in the format "Import rubric from a file" reads."""
    from django.http import HttpResponse

    from . import rubric_file

    event = event_for(request.user, slug, "manage_fields", "judges")
    response = HttpResponse(rubric_file.export_text(event), content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{event.slug}-rubric.json"'
    return response


@never_cache
@login_required
def rubric_import(request, slug):
    """Import a rubric file: choose the file, see what it holds, then confirm. All or nothing."""
    from . import rubric_file

    event = event_for(request.user, slug, "manage_fields", "judges")
    ctx = {"title": "Import rubric from a file"}
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "import":
            raw = request.POST.get("content", "")
        else:
            upload = request.FILES.get("file")
            if upload is None:
                ctx["problems"] = ["Choose a rubric file (.json)."]
                return render(request, "hackathon/rubric_import.html", _ctx(request, event, "rounds", **ctx))
            if upload.size > 1024 * 1024:
                ctx["problems"] = ["That file is over 1 MB; a rubric file is much smaller."]
                return render(request, "hackathon/rubric_import.html", _ctx(request, event, "rounds", **ctx))
            raw = upload.read()
        try:
            spec = rubric_file.parse(raw)
        except rubric_file.RubricFileError as exc:
            ctx["problems"] = exc.problems
            return render(request, "hackathon/rubric_import.html", _ctx(request, event, "rounds", **ctx))
        if action == "import":
            if request.POST.get("confirm") != "1":
                messages.error(request, "Tick the box to confirm the import.")
            else:
                try:
                    rubric_file.apply(event, spec)
                except rubric_file.RubricFileError as exc:
                    ctx["problems"] = exc.problems
                except IntegrityError:
                    ctx["problems"] = ["Nothing was imported: the rounds changed while you were importing. Try again."]
                else:
                    messages.success(request, f"Rubric imported: {len(spec['rounds'])} round(s), {len(spec['bands'])} bands.")
                    return redirect("hackathon_rubric_settings", slug)
        ctx.update(spec=spec, plan=rubric_file.plan(event, spec),
                   content=raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw)
    return render(request, "hackathon/rubric_import.html", _ctx(request, event, "rounds", **ctx))


# --- Ticked rows on the Students, Teams and Faculty lists ---------------------------------------------


def _ticked(request, queryset):
    ids = [int(x) for x in request.POST.getlist("ids") if x.isdigit()]
    return list(queryset.filter(pk__in=ids))


def _email_logins(request, event, who, people):
    """Send login details to ticked people this user may send to; the rest are counted, never sent."""
    if not can_send_logins(request.user, event, who):
        raise PermissionDenied
    sendable = {p.pk for p in login_people(request.user, event, who)[0]}
    role = {"faculty": "faculty", "students": "student"}[who]
    sent = sum(send_login_details(p, event=event, role=role) for p in people if p.pk in sendable)
    not_sent = len(people) - sent
    if sent:
        messages.success(request, f"Login details emailed to {sent}. Each has a new temporary password, valid for a week.")
    if not_sent:
        messages.info(request, f"{not_sent} not sent: no email, sent a moment ago, or not someone you can reset.")


@login_required
@require_POST
def students_bulk(request, slug):
    event = _hackathon(request, slug)
    regs = _ticked(request, _student_regs(event))
    action = request.POST.get("do")
    if not regs:
        messages.error(request, "Tick at least one student.")
    elif action == "email":
        _email_logins(request, event, "students", [r.person for r in regs])
    elif action == "remove":
        must(request.user, "edit_teams", event)
        removed, notes = cancel_all(regs, by=request.user)
        messages.success(request, f"{removed} student{'s' if removed != 1 else ''} removed from this event.")
        for note in notes:
            messages.warning(request, note)
    elif action == "team":
        must(request.user, "edit_teams", event)
        team = Team.objects.filter(event=event, pk=request.POST.get("team")).first() if request.POST.get("team", "").isdigit() else None
        try:
            team, notes = team_tools.put_in_team(event, regs, team=team, new_name=request.POST.get("new_name", ""))
        except team_tools.TeamError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"{len(regs)} student{'s' if len(regs) != 1 else ''} now in {team.name}.")
            for note in notes:
                messages.warning(request, note)
    else:
        raise Http404
    return redirect("hackathon_manage_students", slug)


@login_required
@require_POST
def teams_bulk(request, slug):
    from . import bulk

    event = event_for(request.user, slug, "edit_teams", "teams")
    teams = _ticked(request, Team.objects.filter(event=event))
    action = request.POST.get("do")
    if not teams:
        messages.error(request, "Tick at least one team.")
    elif action == "delete":
        deleted, kept = bulk.delete_teams(teams)
        messages.success(request, f"{deleted} team{'s' if deleted != 1 else ''} deleted. Their students are under Not in a team.")
        for note in kept:
            messages.warning(request, note)
    elif action == "room":
        room = Room.objects.filter(event=event, pk=request.POST.get("room")).first() if request.POST.get("room", "").isdigit() else None
        if room is None:
            messages.error(request, "Choose a room.")
        else:
            problems = bulk.move_teams_problems(teams, room)
            if problems:
                for p in problems:
                    messages.error(request, p)
            else:
                moved = bulk.move_teams(teams, room)
                messages.success(request, f"{moved} team{'s' if moved != 1 else ''} moved to {room.name}.")
    else:
        raise Http404
    return redirect("hackathon_manage_teams", slug)


@login_required
@require_POST
def faculty_bulk(request, slug):
    from . import bulk

    event = event_for(request.user, slug, block="judges")
    roles = _ticked(request, event.jobs.judges().select_related("person"))
    action = request.POST.get("do")
    if not roles:
        messages.error(request, "Tick at least one faculty member.")
    elif action == "email":
        _email_logins(request, event, "faculty", [r.person for r in roles if r.is_active])
    elif action == "remove":
        must(request.user, "add_judges", event)
        removed, off = bulk.remove_faculty(roles)
        messages.success(request, f"{removed} removed from this event's faculty.")
        if off:
            messages.warning(request, f"{off} {'has' if off == 1 else 'have'} allocations, so they were switched off instead of removed.")
    else:
        raise Http404
    return redirect("hackathon_manage_faculty", slug)
