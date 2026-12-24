from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import capfirst
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.models import EventJob
from access.rules import Rights, can, is_admin, must
from access.selectors import event_for, events_where
from access.services import give_job
from events.models import Event
from judging import allocation, rubric, rubric_file, services as marking
from judging.models import Assignment, Round
from judging.selectors import rounds_for_students, rounds_to_judge
from people.finder import clean_id, find
from people.navigation import next_page
from registrations.models import Registration
from spreadsheets.reading import NotExcel, column_letter, sheet_names
from spreadsheets.writing import download
from teams import services as team_tools
from teams.models import Room, Team, TeamMember
from teams.selectors import locked_reason, own_place, size_limits, teams_to_mentor, work_of
from teams.signup import bring_teammate, create_team
from times.selectors import by_time, next_time, times_of, times_of_each

from . import imports, judging_views, services
from .day_views import RandomForm
from .exports import credentials_file
from .forms import AllocateForm, CredentialsForm, MarksForm, MoveTeamForm, UploadForm
from .samples import sample_file

# --- Admins and organisers ------------------------------------------------------


@never_cache
@login_required
def dashboard(request, slug):
    event = event_for(request.user, slug)
    if not event.is_hackathon:
        return redirect("event_home", slug)
    rounds = list(Round.objects.filter(event=event).prefetch_related("criteria"))
    rooms = list(Room.objects.filter(event=event).annotate(team_count=Count("teams")).order_by("block", "floor", "name"))
    allocations = (
        Assignment.objects.filter(round__event=event)
        .select_related("faculty__person", "team__room", "round")
        .order_by("faculty__person__full_name")
    )
    grid = defaultdict(lambda: defaultdict(dict))  # round -> room -> {faculty: [done, total]}
    for a in allocations:
        cell = grid[a.round_id][a.team.room_id].setdefault(a.faculty, [0, 0])
        cell[1] += 1
        cell[0] += bool(a.submitted_at)
    round_rows = [
        (r, [(room, sorted(grid[r.pk][room.pk].items(), key=lambda kv: kv[0].person.display_name)) for room in rooms],
         sorted(grid[r.pk][None].items(), key=lambda kv: kv[0].person.display_name))
        for r in rounds
    ]
    confirmed = Registration.objects.filter(event=event, status=Registration.Status.CONFIRMED)
    teams = (
        Team.objects.filter(event=event).select_related("room", "mentor")
        .annotate(size=Count("members", distinct=True)).order_by("room__name", "name")
    )
    default_expiry = timezone.localtime(max(event.ends_at, timezone.now()) + timedelta(days=2))
    return render(
        request,
        "hackathon/dashboard.html",
        {
            "event": event,
            "is_admin": is_admin(request.user),
            "can": Rights(request.user, event),
            "eliminating": rubric.eliminating(event),
            "rounds": round_rows,
            "rooms": rooms,
            "teams": teams,
            "faculty": event.jobs.judges().select_related("person").annotate(
                total=Count("assignments"), done=Count("assignments", filter=Q(assignments__submitted_at__isnull=False))
            ).order_by("person__full_name"),
            "organisers": event.jobs.organisers().select_related("person"),
            "students": confirmed.count(),
            "without_team": confirmed.filter(team_membership__isnull=True).count(),
            "teams_without_room": teams.filter(room__isnull=True).count(),
            "allocated": allocations.count(),
            "submitted": allocations.filter(submitted_at__isnull=False).count(),
            "warnings": allocation.two_rooms(event) + allocation.not_theirs_any_more(event),
            "upload_form": UploadForm(),
            "allocate_form": AllocateForm(event=event),
            "random_form": RandomForm(event=event),
            "pending_requests": _pending_requests(request.user, event),
            "credentials_form": CredentialsForm(initial={"expires_at": default_expiry.strftime("%Y-%m-%dT%H:%M")}),
        },
    )


def _pending_requests(user, event) -> int:
    from .models import FacultyRequest

    pending = FacultyRequest.objects.filter(status=FacultyRequest.Status.PENDING)
    if is_admin(user):
        return pending.count()
    return pending.filter(event=event).count() if can(user, "approve_requests", event) else 0


@login_required
@require_POST
def upload(request, slug, kind):
    """Step 1: keep the uploaded file, then go to the column-matching step."""
    from .models import ImportUpload

    event = event_for(request.user, slug, block="excel")
    _import_allowed(request, event, kind)
    form = UploadForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, " ".join(form.errors.get("file", ["Choose a file."])))
        return redirect(request.META.get("HTTP_REFERER") or reverse_lazy_dashboard(slug))
    content = form.cleaned_data["file"].read()
    try:
        sheet_names(content)
    except NotExcel as exc:
        messages.error(request, str(exc))
        return redirect("hackathon_dashboard", slug)
    item = ImportUpload.objects.create(event=event, kind=kind, user=request.user, filename=form.cleaned_data["file"].name, content=content)
    return redirect("hackathon_import", slug, item.pk)


def reverse_lazy_dashboard(slug):
    from django.urls import reverse

    return reverse("hackathon_dashboard", args=[slug])


def _import_allowed(request, event, kind):
    must(request.user, "import", event)
    if kind not in imports.kinds_for(event, admin=True):
        raise Http404
    if kind not in imports.kinds_for(event, admin=is_admin(request.user)):
        raise PermissionDenied


@never_cache
@login_required
def import_start(request, slug):
    """"Import from Excel": choose what the file holds, then upload it."""
    event = event_for(request.user, slug, "import", "excel")
    if request.method == "POST":
        return upload(request, slug, request.POST.get("kind", ""))
    return render(request, "hackathon/import_start.html", {
        "event": event, "kinds": imports.kinds_for(event, admin=is_admin(request.user)).items(), "chosen": request.GET.get("kind", "students"),
        "upload_form": UploadForm(), "largest_team": size_limits(event)[1],
    })


def _new_field(event, kind, header):
    """"+ New field": a short-text custom field named after the column's header."""
    from django.utils.text import slugify

    from .models import FieldDefinition

    applies = imports.NEW_FIELD_FOR[kind]
    label = header or "New field"
    existing = FieldDefinition.objects.filter(event=event, applies_to=applies, label__iexact=label).first()
    if existing:
        return existing
    base = slugify(label)[:40] or "field"
    key, n = base, 2
    while FieldDefinition.objects.filter(event=event, applies_to=applies, key=key).exists():
        key, n = f"{base}-{n}", n + 1
    last = FieldDefinition.objects.filter(event=event, applies_to=applies).order_by("-position").first()
    return FieldDefinition.objects.create(event=event, applies_to=applies, key=key, label=label, position=(last.position + 1 if last else 20))


@never_cache
@login_required
def import_step(request, slug, pk):
    """Steps 2 to 4: say what each Excel column is, check every row, then import the valid rows."""
    from .models import ImportUpload

    event = event_for(request.user, slug, block="excel")
    item = get_object_or_404(ImportUpload, pk=pk, event=event)
    _import_allowed(request, event, item.kind)
    words = imports.sheet_words(event, item.kind)
    if item.imported_at:
        return render(request, "hackathon/import_steps.html", {"event": event, "item": item, "title": words.name, "step": 4, "result": item.result})
    action = request.POST.get("action") if request.method == "POST" else None
    if action == "sheet":
        item.sheet_name = request.POST.get("sheet", "")
        raw = request.POST.get("header_row", "")
        item.header_row = int(raw) if raw.isdigit() else 0
        item.mapping = {}
        item.save(update_fields=["sheet_name", "header_row", "mapping"])
        return redirect("hackathon_import", slug, item.pk)
    headers, rows, numbers = imports.read_item(item)
    can_fields = can(request.user, "manage_fields", event) and item.kind in imports.NEW_FIELD_FOR
    targets_ = imports.targets(event, item.kind, request.user)
    mapping = item.mapping or imports.auto_match(headers, targets_, imports.saved_mapping(event, item.kind))
    mapping = {t.key: mapping.get(t.key) for t in targets_}
    twice = []
    if request.method == "POST" and any(k.startswith("col_") for k in request.POST):
        chosen = {}
        for i, header in enumerate(headers):
            value = request.POST.get(f"col_{i}", "")
            if value == "__new__" and can_fields:
                value = f"f:{_new_field(event, item.kind, header).key}"
            if value:
                chosen.setdefault(value, []).append(i)
        targets_ = imports.targets(event, item.kind, request.user)  # may include a field just added
        known = {t.key: t for t in targets_}
        mapping = {t.key: None for t in targets_}
        for key, cols in chosen.items():
            if key not in known:
                continue
            mapping[key] = cols[0]
            if len(cols) > 1:
                letters = " and ".join(map(column_letter, cols))
                twice.append(f"Columns {letters} are both used as \"{known[key].label}\". Use each field once.")
        item.mapping = mapping
        item.save(update_fields=["mapping"])
    elif request.method == "POST" and any(k.startswith("map_") for k in request.POST):  # field-first form, still accepted
        for t in targets_:
            raw = request.POST.get(f"map_{t.key}", "")
            mapping[t.key] = int(raw) if raw.isdigit() and int(raw) < len(headers) else None
        item.mapping = mapping
        item.save(update_fields=["mapping"])
    if request.method == "POST" and any(k.startswith("const_key_") for k in request.POST):
        known = {t.key for t in targets_}
        constants = {}
        for i in range(3):
            key, value = request.POST.get(f"const_key_{i}", ""), request.POST.get(f"const_val_{i}", "").strip()
            if key in known and value and mapping.get(key) is None:
                constants[key] = value
        item.constants = constants
        item.save(update_fields=["constants"])
    if request.method == "POST" and item.kind == "students" and request.POST.get("team_mode") in services.TEAM_MODES:
        item.options = {**item.options, "team_mode": request.POST["team_mode"]}
        item.save(update_fields=["options"])
    from . import bulk

    can_replace = item.kind in bulk.REPLACE_KINDS and can(request.user, bulk.replace_right(item.kind), event)
    if request.method == "POST" and request.POST.get("old_list") in ("add", "replace"):
        item.options = {**item.options, "replace": can_replace and request.POST["old_list"] == "replace"}
        item.save(update_fields=["options"])
    if item.options.get("replace") and not can_replace:
        raise PermissionDenied
    c_headers, c_rows, c_mapping = imports.with_constants(headers, rows, mapping, item.constants)
    mode = imports.team_mode(c_mapping, item.options) if item.kind == "students" else ""
    no_team = imports.no_team_rows(c_headers, c_rows, c_mapping, numbers, mode) if item.kind == "students" else []
    teams_preview = imports.team_preview(event, c_headers, c_rows, c_mapping, numbers, mode) if item.kind == "students" else {}
    leaving = imports.leaving_a_team(event, no_team)
    errors, warnings = imports.sheet_checks(c_headers, c_rows, c_mapping, targets_, item.kind, item.options.get("team_mode", ""))
    warnings += teams_preview.get("warnings", [])
    if leaving and len(no_team) == len(rows):
        column = headers[mapping[services.team_column_for(mode)]]
        warnings.insert(0, f"The column \"{column}\" is empty, so {leaving} of these people would be taken out of the team they are in. "
                           f"To leave every team as it is, choose \"Skip this column\" for it.")
    errors = twice + errors
    problems, notes, step, new_people, replace_plan = None, [], 2, 0, None
    if action in ("check", "import") and not errors and imports.replacing(item.kind, item.options):
        replace_plan = bulk.replace_plan(event, item.kind, bulk.sheet_keys(item.kind, c_headers, c_rows, c_mapping))
    if action == "import" and replace_plan and replace_plan.remove and request.POST.get("confirm_replace") != "1":
        messages.error(request, "Tick the box to confirm removing the old rows that aren't in this sheet.")
        action = "check"
    if action in ("check", "import") and not errors:
        checked = imports.row_checks(event, item.kind, c_headers, c_rows, c_mapping, targets_, options=item.options)
        found, new_people = checked.problems, checked.new_here
        problems = {numbers[line - 2]: imports.real_rows(msgs, numbers) for line, msgs in found.items() if 0 <= line - 2 < len(numbers)}
        notes = [note for note in imports.real_rows(checked.notes, numbers) if note not in warnings]
        step = 3
        if action == "import":
            valid = {line for line in range(2, len(rows) + 2) if line not in found}
            with transaction.atomic():
                report = imports.run_import(item, mapping, valid, request.user)
                emailed = 0
                if request.POST.get("email_new") == "1":
                    from registrations.models import Registration as Reg
                    from registrations.notify import notify_added

                    for registration in Reg.objects.filter(pk__in=set(report.added)).select_related("person", "event"):
                        emailed += notify_added(registration)
            skipped = {str(line): msgs for line, msgs in problems.items()}
            for message in imports.real_rows(report.problems, numbers):  # anything refused at the last moment
                line = message.split(":")[0].split(",")[0].replace("Row ", "")
                if line.isdigit():
                    skipped.setdefault(line, []).append(message)
            summary = report.summary(words.adds)
            if report.removed:
                summary += f" {len(report.removed)} removed (not in the new sheet)."
            item.result = {"summary": summary, "added": report.created, "updated": report.updated, "emailed": emailed,
                           "skipped": skipped, "warnings": imports.real_rows(report.warnings, numbers),
                           "removed": report.removed, "kept": report.kept}
            item.imported_at = timezone.now()
            item.save(update_fields=["result", "imported_at"])
            imports.remember(event, item.kind, headers, {k: v for k, v in mapping.items() if v is not None and v < len(headers)})
            return redirect("hackathon_import", slug, item.pk)
    return render(request, "hackathon/import_steps.html", {
        "event": event, "item": item, "title": words.name, "step": step, "targets": targets_,
        "columns": imports.columns_view(headers, rows, mapping), "sheets": sheet_names(item.content),
        "unmapped": [t for t in targets_ if mapping.get(t.key) is None],
        "constant_rows": (list(item.constants.items()) + [("", "")] * 3)[:3],
        "errors": errors, "warnings": warnings, "problems": sorted((problems or {}).items()), "notes": notes,
        "valid_count": len(rows) - len(problems or {}), "row_count": len(rows), "can_fields": can_fields, "new_people": new_people,
        "can_define_fields": can(request.user, "manage_fields", event),
        "no_team": no_team, "leaving": leaving, "team_mode": mode, "team_modes": services.TEAM_MODES.items(),
        "team_summary": teams_preview.get("summary", ""), "can_replace": can_replace, "replacing": imports.replacing(item.kind, item.options),
        "replace_remove": [bulk._label(r) for r in replace_plan.remove] if replace_plan else [],
        "replace_who": words.who[len(replace_plan.remove) != 1] if replace_plan else "",
        "replace_keep": [(bulk._label(r), why) for r, why in replace_plan.keep] if replace_plan else [],
    })


@login_required
def import_skipped(request, slug, pk):
    from .models import ImportUpload

    event = event_for(request.user, slug, block="excel")
    item = get_object_or_404(ImportUpload, pk=pk, event=event, imported_at__isnull=False)
    _import_allowed(request, event, item.kind)
    return download(f"{event.slug}-{item.kind}-skipped-rows.xlsx", imports.skipped_rows(item))


@login_required
def template(request, slug, kind):
    """The sample of a sheet: its columns, an example, and what goes in them."""
    event = event_for(request.user, slug, block="excel")
    if kind not in imports.kinds_for(event, admin=True):
        raise Http404
    return download(*sample_file(event, kind))


@login_required
@require_POST
def allocate(request, slug):
    event = event_for(request.user, slug, "edit_allocations", "judges")
    form = AllocateForm(request.POST, event=event)
    if not form.is_valid():
        messages.error(request, "Choose a round, a faculty member and a room.")
        return redirect("hackathon_dashboard", slug)
    round_, faculty, room = (form.cleaned_data[k] for k in ("round", "faculty", "room"))
    if request.POST.get("action") == "remove":
        removed, kept = allocation.take_away(round_.assignments.filter(faculty=faculty, team__room=room))
        messages.success(request, f"Removed {faculty} from {room.name} in {round_} ({removed} team(s)).")
        if kept:
            messages.warning(request, f"{kept} allocation(s) already have marks, so they were kept. An admin can remove them.")
        return redirect("hackathon_dashboard", slug)
    teams = list(room.teams.select_related("room"))
    if not teams:
        messages.warning(request, f"{room.name} has no teams yet. Allocate again after adding them.")
        return redirect("hackathon_dashboard", slug)
    try:
        made, refused = allocation.give_teams(round_, [faculty], teams)
    except allocation.AllocationError as exc:
        messages.error(request, str(exc))
        return redirect("hackathon_dashboard", slug)
    messages.success(request, f"{faculty} judges {room.name} in {round_}: {made} new team(s).")
    for one in refused:
        messages.warning(request, str(one))
    return redirect("hackathon_dashboard", slug)


@login_required
@require_POST
def round_action(request, slug, pk, action):
    event = event_for(request.user, slug, block="judges")
    round_ = get_object_or_404(Round, pk=pk, event=event)
    must(request.user, "publish" if action in ("publish", "unpublish") else "edit_rounds", event)
    if action == "open":
        marking.open_round_now(round_)
        messages.success(request, f"{round_} is open for marking now.")
    elif action == "close":
        marking.close_round_now(round_)
        messages.success(request, f"{round_} is closed. Faculty can no longer change marks.")
    elif action == "publish":
        marking.show_marks(round_)
        messages.success(request, f"Results for {round_} published: each team sees its own marks.")
    elif action == "unpublish":
        marking.hide_marks(round_)
        messages.success(request, f"Results for {round_} hidden again.")
    else:
        raise Http404
    return redirect(_rounds_page(event), slug)


def _rounds_page(event) -> str:
    """The page with the buttons that open a round, close it, and show the teams their marks."""
    return "hackathon_dashboard" if event.is_hackathon else "hackathon_manage_rounds"


@login_required
@require_POST
def move_team(request, slug, pk):
    event = event_for(request.user, slug, block="rooms")
    team = get_object_or_404(Team, pk=pk, event=event)
    must(request.user, "edit_teams", event)
    form = MoveTeamForm(request.POST, event=event)
    if form.is_valid():
        from .rooms import why_not_move

        room = form.cleaned_data["room"]
        problems = why_not_move([team], room) if room and room.pk != team.room_id else []
        if problems:
            for p in problems:
                messages.error(request, f"{team.name} not moved: {p}")
            return redirect("hackathon_dashboard", slug)
        services.set_team_room(team, room)
        messages.success(request, f"{team.name} is now in {room.name if room else 'no room'}.")
    return redirect("hackathon_dashboard", slug)


@login_required
@require_POST
def logins(request, slug):
    event = event_for(request.user, slug, block="judges")
    must(request.user, "make_logins", event)
    form = CredentialsForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose who gets passwords and when they stop working.")
        return redirect("hackathon_dashboard", slug)
    if form.cleaned_data["expires_at"] <= timezone.now():
        messages.error(request, "Choose an expiry time in the future.")
        return redirect("hackathon_dashboard", slug)
    issued = services.issue_credentials(event, form.cleaned_data["expires_at"], form.cleaned_data["which"], by=request.user)
    if not issued:
        messages.info(request, "Everyone already has a password. Choose \"Everyone\" to make new temporary ones.")
        return redirect("hackathon_dashboard", slug)
    return download(*credentials_file(event, issued, request.user))


@never_cache
@login_required
def marks(request, slug):
    """Every mark from every faculty member, read-only (admins change marks in the admin)."""
    event = event_for(request.user, slug, "see_marks", "judges")
    if not event.is_hackathon:
        return judging_views.marks(request, event)
    rounds = []
    for round_ in Round.objects.filter(event=event).prefetch_related("criteria"):
        criteria = list(round_.criteria.all())
        rows = []
        for a in (
            Assignment.objects.filter(round=round_)
            .select_related("faculty__person", "team__room")
            .prefetch_related("scores")
            .order_by("team__room__name", "team__name", "faculty__person__full_name")
        ):
            given = {s.criterion_id: s.marks for s in a.scores.all()}
            rows.append((a, [given.get(c.pk) for c in criteria], sum(given.values(), Decimal("0")) if given else None))
        rounds.append((round_, criteria, rows))
    return render(
        request, "hackathon/marks.html",
        {"event": event, "rounds": rounds, "can": Rights(request.user, event)},
    )


# --- Faculty giving marks ---------------------------------------------------------


@never_cache
@login_required
def judge_event(request, slug):
    role = get_object_or_404(request.user.jobs.judges().active().select_related("event"), event__slug=slug)
    rounds = rounds_to_judge(role, "team__members__registration__person", "scores")
    for judged in rounds:
        judged.assignments = by_time(role.event, judged.round, judged.assignments)
    return render(request, "hackathon/judge_event.html", {"role": role, "event": role.event, "rounds": rounds})


@never_cache
@login_required
def mark(request, pk):
    # Only the faculty member's own allocation: anyone else's team is a 404.
    assignment = get_object_or_404(
        Assignment.objects.select_related("round__event", "team__room", "team__mentor", "faculty"),
        pk=pk, faculty__person=request.user, faculty__is_active=True,
    )
    round_ = assignment.round
    ids = rubric.eligible_team_ids(round_)
    if ids is not None and assignment.team_id not in ids:
        raise Http404("This team did not advance to this round.")
    criteria = round_.criteria.all()
    given = {s.criterion_id: s for s in assignment.scores.all()}
    scores = {pk: s.marks for pk, s in given.items()}
    settings_row = rubric.settings_for(round_.event)
    final = not Round.objects.filter(event=round_.event, position__gt=round_.position).exists()
    extras = {
        "prompts": rubric.prompts(round_), "red_flags": settings_row.red_flags, "self_score_max": settings_row.self_score_max,
        "recommendations": settings_row.recommendations if final else [], "allow_override": round_.allow_override,
    }
    form = MarksForm(request.POST or None, criteria=criteria, scores=given, assignment=assignment, extras=extras)
    is_open = round_.is_open()
    if request.method == "POST" and form.is_valid():
        submitting = "submit" in request.POST
        if not submitting or form.require_all():
            try:
                marking.save_ratings(assignment, form.ratings(), form.cleaned_data["remarks"], submitting, form.extra_values())
            except (marking.MarkingClosed, ValidationError) as exc:
                messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))
                return redirect("hackathon_mark", assignment.pk)
            if submitting:
                messages.success(request, f"Marks for {assignment.team.name} submitted.")
                return redirect("hackathon_judge_event", round_.event.slug)
            messages.success(request, "Saved. You can change these until you submit or the round closes.")
            return redirect("hackathon_mark", assignment.pk)
    members = [m.registration.person for m in assignment.team.members.select_related("registration__person")]
    with_bands = rubric.names_bands(round_.event)
    return render(
        request, "hackathon/mark.html",
        {
            "assignment": assignment, "event": round_.event, "round": round_, "team": assignment.team,
            "times": {each: time for each, time in times_of(assignment.team).items() if each == round_},
            "members": members, "form": form, "is_open": is_open, "out_of": round_.out_of,
            "total": sum(scores.values()) if scores else None,
            "editable": is_open and not assignment.is_submitted,
            "guidance": settings_row.guidance,
            "bands": rubric.bands(round_.event) if with_bands else [],
            "band_rows": rubric_file.band_rows(round_.event) if with_bands else [],
            "saved_bands": {c.pk: rubric.band_for(round_.event, scores.get(c.pk), c.max_marks) for c in criteria} if with_bands else {},
        },
    )


# --- Mentors ----------------------------------------------------------------------


@never_cache
@login_required
def mentor_event(request, slug):
    """The teams that someone mentors, and when the rounds are. Nothing on this page comes from the marks."""
    job = get_object_or_404(request.user.jobs.mentors().active().select_related("event"), event__slug=slug)
    teams = teams_to_mentor(job, "members__registration__person")
    times = times_of_each(job.event, teams)
    return render(request, "hackathon/mentor_event.html", {
        "event": job.event, "rounds": job.event.rounds.all(),
        "teams": [(team, [member.registration.person for member in team.members.all()], times[team.pk]) for team in teams],
    })


# --- Students ---------------------------------------------------------------------


# What a student sees about their own team. The mentor is hidden; set this to True to show them again.
SHOW_MENTOR_TO_STUDENTS = False


@never_cache
@login_required
def my_hackathon(request, slug):
    """A student's own page at a hackathon. Never shows another team's data."""
    registration = own_place(request.user, slug)
    event = registration.event
    if not event.is_hackathon:
        return redirect("own_team", slug)
    membership = TeamMember.objects.filter(registration=registration).select_related("team__room", "team__mentor").first()
    team = membership.team if membership else None
    members = (
        [m.registration.person for m in team.members.select_related("registration__person").order_by("registration__person__full_name")]
        if team else [request.user]
    )
    from .fields import custom_values, display, ensure_fields

    values = custom_values(event, request.user)
    extra_details = [(d.label, display(d, values.get(d.key))) for d in ensure_fields(event, "student") if not d.builtin and values.get(d.key) not in (None, "")]
    low, high = size_limits(event)
    team_members = list(team.members.select_related("registration__person").order_by("registration__person__full_name")) if team else []
    times = times_of(team) if team else {}
    return render(
        request, "hackathon/my_hackathon.html",
        {"event": event, "registration": registration, "person": request.user, "team": team, "members": members,
         "rounds": rounds_for_students(event, team, times), "next_time": next_time(times), "work": work_of(event),
         "extra_details": extra_details, "show_mentor": SHOW_MENTOR_TO_STUDENTS,
         "locked_reason": locked_reason(event), "is_leader": bool(membership and membership.is_leader),
         "team_members": team_members, "low": low, "high": high, "mate_slots": range(1, high),
         "form_name": request.session.pop("team_form_name", ""), "form_ids": request.session.pop("team_form_ids", [])},
    )


@login_required
@require_POST
def my_team(request, slug):
    """A student's own team at a hackathon: create it (they lead it), or, as its leader, add or remove teammates by KL ID."""
    registration = own_place(request.user, slug)
    event = registration.event
    action = request.POST.get("action")
    try:
        if action == "create":
            ids = [request.POST.get(f"mate_{n}", "") for n in range(1, size_limits(event)[1])]
            try:
                mates = [{"student_id": student_id} for student_id in map(clean_id, ids) if student_id]
                team = create_team(registration, request.POST.get("name", ""), mates)
            except team_tools.TeamError:
                request.session["team_form_name"] = request.POST.get("name", "")[:150]
                request.session["team_form_ids"] = [i[:20] for i in ids]
                raise
            messages.success(request, f"Team {team.name} created. You're its leader.")
        elif action == "add":
            student_id = clean_id(request.POST.get("student_id"))
            if not student_id:
                raise team_tools.TeamError("Type your teammate's KL ID.")
            added = bring_teammate(registration, {"student_id": student_id})
            messages.success(request, f"{added.person.display_name} added to your team.")
        elif action == "remove":
            removed = team_tools.remove_teammate(registration, request.POST.get("member"))
            messages.success(request, f"{removed.person.display_name} removed from your team.")
        elif action == "rename":
            team = team_tools.name_team(registration, request.POST.get("name", ""))
            messages.success(request, f"Your team is now called {team.name}.")
        else:
            raise Http404
    except team_tools.TeamError as exc:
        messages.error(request, str(exc))
    return redirect("my_hackathon", slug)


# --- Faculty self-registration ------------------------------------------------------


@never_cache
@login_required
def faculty_register(request):
    from .forms import FacultyRequestForm
    from .models import FacultyRequest

    person, next_url = request.user, next_page(request)
    if person.is_faculty:
        messages.info(request, "You're already faculty on the portal.")
        return redirect("my_events")
    pending = FacultyRequest.objects.filter(person=person, status=FacultyRequest.Status.PENDING).first()
    last = pending or FacultyRequest.objects.filter(person=person).first()
    form = None
    if not pending:
        form = FacultyRequestForm(request.POST or None, initial={"full_name": person.full_name, "phone": person.phone, "department": person.branch})
        if request.method == "POST" and form.is_valid():
            try:
                services.request_faculty(person, form.cleaned_data)
            except services.RequestError as exc:
                messages.error(request, str(exc))
            except IntegrityError:
                messages.info(request, "Your request is already waiting for an admin.")
            else:
                messages.success(request, "Request sent. An admin will check it; you'll get an email either way.")
            return redirect(next_url or "faculty_register")
    return render(request, "hackathon/faculty_register.html", {"form": form, "pending": pending, "last": last, "next": next_url})


@never_cache
@login_required
def faculty_requests(request):
    from .forms import DecisionForm
    from .models import FacultyRequest

    user = request.user
    visible = FacultyRequest.objects.all()
    if not is_admin(user):
        events = events_where(user, "approve_requests")
        if not events.exists():
            raise PermissionDenied
        visible = visible.filter(event__in=events)
    if request.method == "POST":
        req = get_object_or_404(visible, pk=request.POST.get("request"))
        form = DecisionForm(request.POST)
        note = form.cleaned_data["note"] if form.is_valid() else ""
        try:
            if request.POST.get("decision") == "approve":
                services.approve_faculty_request(req, request.user, note, allow_duplicates=request.POST.get("anyway") == "1")
                messages.success(request, f"{req.full_name} is now faculty. They've been emailed.")
            elif request.POST.get("decision") == "reject":
                services.reject_faculty_request(req, request.user, note)
                messages.success(request, f"{req.full_name}'s request was rejected. They've been emailed.")
        except services.RequestError as exc:
            messages.error(request, str(exc))
        return redirect("faculty_requests")
    pending = list(visible.filter(status=FacultyRequest.Status.PENDING).select_related("person", "event"))
    rows = [(r, r.duplicates()) for r in pending]
    decided = visible.exclude(status=FacultyRequest.Status.PENDING).select_related("person", "event", "decided_by")[:30]
    return render(request, "hackathon/faculty_requests.html", {"rows": rows, "decided": decided, "decision_form": DecisionForm()})



# --- Admins, and organisers with the switch: changing marks, jury switch, adding faculty ----


@never_cache
@login_required
def change_marks(request, slug, pk):
    """Change one allocation's marks, or reopen it, with a recorded reason."""
    from .forms import ChangeMarksForm

    event = event_for(request.user, slug, block="judges")
    assignment = get_object_or_404(
        Assignment.objects.select_related("round", "faculty__person", "team__room"), pk=pk, round__event=event
    )
    can_change = can(request.user, "change_marks", event)
    can_reopen = can(request.user, "reopen_marks", event)
    if not (can_change or can_reopen):
        raise PermissionDenied
    criteria = list(assignment.round.criteria.all())
    given = {s.criterion_id: s for s in assignment.scores.all()}
    form = ChangeMarksForm(request.POST or None, criteria=criteria, scores=given, assignment=assignment)
    if request.method == "POST":
        reopening = request.POST.get("action") == "reopen"
        must(request.user, "reopen_marks" if reopening else "change_marks", event)
        if form.is_valid():
            try:
                if reopening:
                    marking.reopen_marks(assignment, request.user, form.cleaned_data["reason"])
                    messages.success(request, f"Reopened: {assignment.faculty} can change these marks again while the round is open.")
                else:
                    marking.change_marks(assignment, request.user, form.ratings(), form.cleaned_data["reason"], form.cleaned_data["remarks"])
                    messages.success(request, "Marks changed. The reason is recorded and appears in the marks Excel.")
                return redirect("hackathon_marks", slug)
            except ValidationError as exc:
                form.add_error(None, exc)
    return render(
        request, "hackathon/change_marks.html",
        {"event": event, "assignment": assignment, "form": form, "can_change": can_change, "can_reopen": can_reopen,
         "history": assignment.changes.select_related("changed_by")},
    )


@login_required
@require_POST
def jury_switch(request, slug):
    event = event_for(request.user, slug, "publish", "judges")
    event.show_jury_to_students = request.POST.get("show") == "1"
    event.save(update_fields=["show_jury_to_students"])
    messages.success(request, "Students now see their jury." if event.show_jury_to_students else "The jury is hidden from students.")
    return redirect(_rounds_page(event), slug)


@login_required
@require_POST
def add_faculty(request, slug):
    event = event_for(request.user, slug, "add_judges", "judges")
    text = request.POST.get("who", "").strip()
    match = find(email=text) if "@" in text else find(employee_id=text, login_id=text)
    if match.person:
        _, created = give_job(event, match.person, EventJob.Job.JUDGE, by=request.user)
        messages.success(request, f"{match.person.display_name} {'added to' if created else 'is already on'} this event's faculty.")
    elif match.problem:
        messages.error(request, f"{capfirst(match.problem)}.")
    else:
        messages.error(request, f"Nobody on the portal matches \"{text}\". Upload them in the faculty Excel, or ask them to register as faculty.")
    return redirect("hackathon_dashboard", slug)


# --- Sign-in invites (any event) -----------------------------------------------------------------


def _invite_event(request, slug):

    event = get_object_or_404(Event, slug=slug)
    if is_admin(request.user) or (event.has("teams") and can(request.user, "email_people", event)):
        return event
    raise PermissionDenied


def _invite_status(event):
    """{registration id: (attempts, latest status)} from the invite emails in the outbox."""
    from mailer.models import OutboxEmail

    status = {}
    for key, state in OutboxEmail.objects.filter(dedupe_key__startswith=f"invite-{event.pk}-").order_by("created_at").values_list("dedupe_key", "status"):
        _, _, reg_id, attempt = key.split("-")
        status[int(reg_id)] = (max(int(attempt), status.get(int(reg_id), (0, ""))[0]), state)
    return status


@never_cache
@login_required
def invites(request, slug):
    """Preview, then email every participant that they can sign in. Never sends twice without a confirm."""
    import math

    from django.conf import settings as conf

    from mailer.models import OutboxEmail
    from registrations.notify import send_invite

    event = _invite_event(request, slug)
    regs = list(Registration.objects.filter(event=event, status=Registration.Status.CONFIRMED)
                .select_related("person", "team_membership__team__room", "team_membership__team__mentor").order_by("person__full_name"))
    status = _invite_status(event)
    if request.method == "POST":
        action = request.POST.get("action")
        if event.is_draft:
            messages.error(request, "The event isn't on the website yet, so nobody hears of it.")
            return redirect("hackathon_invites", slug)
        if not request.POST.get("confirm"):
            messages.error(request, "Tick the box to confirm before sending.")
            return redirect("hackathon_invites", slug)
        if action == "send_new":
            targets = [r for r in regs if r.pk not in status]
        elif action == "resend_failed":
            targets = [r for r in regs if status.get(r.pk, (0, ""))[1] == OutboxEmail.Status.FAILED]
        elif action == "resend_chosen":
            chosen = {int(x) for x in request.POST.getlist("chosen") if x.isdigit()}
            targets = [r for r in regs if r.pk in chosen]
        else:
            raise Http404
        sent = sum(send_invite(r, status.get(r.pk, (0, ""))[0] + 1) for r in targets)
        messages.success(request, f"{sent} invite(s) queued. They go out within the sending limits; sign-in codes go first.")
        return redirect("hackathon_invites", slug)
    teams = [getattr(r, "team_membership", None) for r in regs]
    counts = {"students": len(regs), "no_email": sum(1 for r in regs if not r.person.email)}
    counts.update(
        no_team=sum(1 for m in teams if m is None),
        no_room=sum(1 for m in teams if m is not None and m.team.room_id is None),
        no_mentor=sum(1 for m in teams if m is not None and not (m.team.mentor_id or m.team.mentor_name)),
    )
    states = [status[r.pk][1] for r in regs if r.pk in status]
    progress = {"queued": states.count(OutboxEmail.Status.QUEUED) + states.count("sending"), "sent": states.count(OutboxEmail.Status.SENT),
                "failed": states.count(OutboxEmail.Status.FAILED), "never": sum(1 for r in regs if r.pk not in status)}
    rate = max(1, conf.MAIL_RATE_PER_MINUTE)
    return render(request, "hackathon/invites.html", {
        "event": event, "regs": regs, "status": status, "counts": counts, "progress": progress,
        "allocated": Assignment.objects.filter(round__event=event).exists(),
        "rounds_set": event.rounds.exclude(opens_at=None).exists(),
        "minutes": math.ceil(max(progress["never"], 1) / rate), "rate": rate,
        "rows": [(r, status.get(r.pk)) for r in regs],
    })


# --- Advancing teams between rounds -------------------------------------------------------------


@never_cache
@login_required
def advance_teams(request, slug, pk):
    """Admins: every team's score for a round, the advancement rule, and which teams go on. Ticks are pre-filled."""
    event = event_for(request.user, slug, block="rounds")
    if not is_admin(request.user):
        raise PermissionDenied
    round_ = get_object_or_404(Round, pk=pk, event=event)
    if not event.is_hackathon:
        return judging_views.who_goes_on(request, event, round_)
    teams = list(rubric.eligible_teams(round_).filter(assignments__round=round_).distinct().order_by("name"))
    eliminating = rubric.eliminating(event)
    if request.method == "POST" and not eliminating:
        messages.error(request, "Teams aren't eliminated at this event: every team goes through every round. "
                                "Turn elimination on in Rubric settings first.")
        return redirect("hackathon_advance", slug, pk)
    if request.method == "POST":
        if not request.POST.get("confirm"):
            messages.error(request, "Tick the box to confirm the teams that go on.")
            return redirect("hackathon_advance", slug, pk)
        chosen = {int(x) for x in request.POST.getlist("advance") if x.isdigit()}
        rubric.decide(round_, teams, [team for team in teams if team.pk in chosen], by=request.user)
        messages.success(request, f"{len(chosen & {t.pk for t in teams})} of {len(teams)} teams go on from {round_.name}.")
        return redirect("hackathon_advance", slug, pk)
    rows = []
    for team in teams:
        score = rubric.team_score(round_, team)
        meets, why = rubric.meets_rule(round_, score)
        decided = rubric.outcome(round_, team)
        key_band = ""
        if score and round_.key_criterion_id:
            key_band = rubric.band_for(event, score["criteria"].get(round_.key_criterion_id), round_.key_criterion.max_marks)
        rows.append({"team": team, "score": score, "meets": meets, "why": why, "key_band": key_band,
                     "override": bool(score and score["override"]), "decided": decided,
                     "checked": decided.advanced if decided else meets})
    rows.sort(key=lambda r: -(r["score"]["total"] if r["score"] else -1))
    submitted = Assignment.objects.filter(round=round_, submitted_at__isnull=False).count()
    return render(request, "hackathon/advance.html", {
        "event": event, "round": round_, "rows": rows, "next_round": rubric.next_round(round_),
        "submitted": submitted, "total": Assignment.objects.filter(round=round_).count(), "eliminating": eliminating,
    })
