from django import forms
from django.utils.text import capfirst

from access.models import EventJob
from events.fields import MomentInput
from people.fields import NameField, PhoneField

from .models import STAR_SCALE, Room, Round, marks_for_rating


def plain_number(value):
    """A mark as typed, not as stored: 20 rather than 20.00, 7.5 rather than 7.50."""
    return None if value is None else f"{value.normalize():f}"


class UploadForm(forms.Form):
    file = forms.FileField(
        label="Excel file (.xlsx)",
        widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": ".xlsx"}),
    )

    def clean_file(self):
        f = self.cleaned_data["file"]
        if not f.name.lower().endswith(".xlsx"):
            raise forms.ValidationError("Upload an .xlsx file (Excel). Save older .xls or .csv files as .xlsx first.")
        if f.size > 5 * 1024 * 1024:
            raise forms.ValidationError("The file is over 5 MB.")
        return f


class CredentialsForm(forms.Form):
    which = forms.ChoiceField(
        choices=[("new", "Only people who have no password yet"), ("all", "Everyone (old passwords stop working)")],
        widget=forms.RadioSelect,
        initial="new",
    )
    expires_at = forms.DateTimeField(
        label="Temporary passwords stop working at",
        widget=MomentInput(attrs={"class": "form-control"}),
    )


class AllocateForm(forms.Form):
    round = forms.ModelChoiceField(queryset=Round.objects.none(), widget=forms.Select(attrs={"class": "form-select"}))
    faculty = forms.ModelChoiceField(queryset=EventJob.objects.none(), widget=forms.Select(attrs={"class": "form-select"}))
    room = forms.ModelChoiceField(queryset=Room.objects.none(), widget=forms.Select(attrs={"class": "form-select"}))

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["round"].queryset = Round.objects.filter(event=event)
        self.fields["faculty"].queryset = event.jobs.judges().active().select_related("person")
        self.fields["room"].queryset = Room.objects.filter(event=event)


class MoveTeamForm(forms.Form):
    room = forms.ModelChoiceField(queryset=Room.objects.none(), required=False, empty_label="No room")

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["room"].queryset = Room.objects.filter(event=event)


class BaseCriterionFormSet(forms.BaseInlineFormSet):
    """The criteria of a round, together. Marks that were given already hold them."""

    def clean(self):
        super().clean()
        for form in self.deleted_forms:
            if form.instance.pk and form.instance.scores.exists():
                raise forms.ValidationError(f"Faculty already gave marks for \"{form.instance.label}\", so it can't be deleted.")
        for form in self.forms:
            if form.instance.pk and form.cleaned_data and not form.cleaned_data.get("DELETE"):
                top = form.instance.scores.filter(rating__isnull=True).order_by("-marks").values_list("marks", flat=True).first()
                if top is not None and form.cleaned_data.get("max_marks") is not None and form.cleaned_data["max_marks"] < top:
                    form.add_error("max_marks", f"A faculty member already gave {top.normalize():f}.")


class MarksForm(forms.Form):
    def __init__(self, *args, criteria, scores, assignment, extras=None, **kwargs):
        """scores: {criterion id: Score}. extras: {"prompts": [...], "red_flags": [...], "self_score_max": N,
        "recommendations": [...] (final round), "allow_override": bool}. Without extras the form has just the star
        ratings and remarks. Faculty give 1 to 5 stars per criterion; the marks are worked out on the server."""
        super().__init__(*args, **kwargs)
        self.criteria = list(criteria)
        self.scores = scores
        self.extras = extras or {}
        for c in self.criteria:
            given = scores.get(c.pk)
            self.fields[f"c_{c.pk}"] = forms.TypedChoiceField(
                label=c.label, help_text=c.description, required=False, coerce=int, empty_value=None,
                choices=[(n, f"{n} star{'s' if n > 1 else ''}") for n in range(1, STAR_SCALE + 1)],
                initial=given.rating if given else None, widget=forms.RadioSelect,
                error_messages={"invalid_choice": f"Choose from 1 to {STAR_SCALE} stars."},
            )
        self.fields["remarks"] = forms.CharField(
            required=False, max_length=2000, initial=assignment.remarks,
            widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
        )
        x = self.extras
        self.prompts = list(x.get("prompts") or [])
        for i, prompt in enumerate(self.prompts):
            self.fields[f"comment_{i}"] = forms.CharField(
                label=prompt, required=False, max_length=1000, initial=(assignment.comments or {}).get(prompt, ""),
                widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
            )
        if x.get("red_flags"):
            self.fields["red_flags"] = forms.MultipleChoiceField(
                label="Red flags", required=False, choices=[(f, f) for f in x["red_flags"]],
                initial=assignment.red_flags or [], widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
            )
        if x.get("self_score_max"):
            self.fields["self_score"] = forms.DecimalField(
                label=f"Student self-score (out of {x['self_score_max']})", required=False, min_value=0,
                max_value=x["self_score_max"], decimal_places=2, max_digits=6, initial=assignment.self_score,
                widget=forms.NumberInput(attrs={"class": "form-control", "style": "max-width:8rem"}),
            )
        if x.get("recommendations"):
            self.fields["recommendation"] = forms.ChoiceField(
                label="Recommendation", required=False, initial=assignment.recommendation,
                choices=[("", "—")] + [(r, r) for r in x["recommendations"]], widget=forms.Select(attrs={"class": "form-select"}),
            )
        if x.get("allow_override"):
            self.fields["advance_anyway"] = forms.BooleanField(
                label="Recommend advancing this team anyway (for example, it pivoted well)", required=False,
                initial=assignment.advance_anyway,
            )

    def comment_rows(self):
        return [self[f"comment_{i}"] for i in range(len(self.prompts))]

    def extra_values(self):
        d = self.cleaned_data
        out = {"comments": {p: (d.get(f"comment_{i}") or "").strip() for i, p in enumerate(self.prompts)}}
        for key in ("red_flags", "self_score", "recommendation", "advance_anyway"):
            if key in self.fields:
                out[key] = d.get(key)
        return out

    def rows(self):
        """Per criterion: the criterion, its field, the stars chosen (1-5 or None), what each star count is worth, the
        marks now showing and the stored score (whose marks may predate star ratings)."""
        out = []
        for c in self.criteria:
            field = self[f"c_{c.pk}"]
            try:
                chosen = int(field.value())
            except (TypeError, ValueError):
                chosen = None
            if chosen not in range(1, STAR_SCALE + 1):
                chosen = None
            score = self.scores.get(c.pk)
            stars = [(n, plain_number(marks_for_rating(n, c.max_marks))) for n in range(1, STAR_SCALE + 1)]
            shown = stars[chosen - 1][1] if chosen else (plain_number(score.marks) if score else None)
            out.append({"criterion": c, "field": field, "chosen": chosen, "stars": stars, "marks": shown,
                        "max": plain_number(c.max_marks), "score": score,
                        "typed_marks": bool(score and score.rating is None and not chosen)})
        return out

    def ratings(self):
        return {c: self.cleaned_data.get(f"c_{c.pk}") for c in self.criteria}

    def require_all(self):
        """Before submitting, every criterion needs stars (or marks it already has). Unrated never means zero."""
        missing = [c for c in self.criteria if self.cleaned_data.get(f"c_{c.pk}") is None and c.pk not in self.scores]
        for c in missing:
            self.add_error(f"c_{c.pk}", "Choose stars before submitting.")
        return not missing


class FacultyRequestForm(forms.Form):
    full_name = NameField()
    employee_id = forms.CharField(label="Employee ID", max_length=50)
    department = forms.CharField(max_length=150)
    designation = forms.CharField(max_length=100, help_text="For example Assistant Professor.")
    phone = PhoneField()
    event = forms.ModelChoiceField(label="Event you'd like to judge", queryset=None, required=False, empty_label="Not yet")

    def __init__(self, *args, **kwargs):
        from django.utils import timezone

        from events.models import Event

        super().__init__(*args, **kwargs)
        self.fields["event"].queryset = Event.objects.with_block("judges").filter(
            status=Event.Status.PUBLISHED, ends_at__gte=timezone.now()
        ).order_by("starts_at")


class DecisionForm(forms.Form):
    note = forms.CharField(required=False, max_length=500, widget=forms.TextInput(attrs={"class": "form-control form-control-sm", "placeholder": "Note to them (optional)"}))



class ChangeMarksForm(MarksForm):
    """MarksForm plus a required reason (for admins, and organisers who may change marks)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"] = forms.CharField(
            label="Reason (recorded, and shown in the marks Excel)", max_length=500,
            widget=forms.TextInput(attrs={"class": "form-control"}),
        )


class TeamRegistrationForm(forms.Form):
    """A team, registered by its leader (the person signed in) with the teammates' details."""

    team_name = forms.CharField(label="Team name", max_length=150, required=False)

    def __init__(self, *args, event, leader, **kwargs):
        super().__init__(*args, **kwargs)
        self.event, self.leader = event, leader
        self.slots = list(range(2, (event.team_size_max or 1) + 1))
        for n in self.slots:
            self.fields[f"m{n}_name"] = forms.CharField(label=f"Member {n} name", max_length=150, required=False,
                                                        widget=forms.TextInput(attrs={"placeholder": "Name", "aria-label": f"Member {n} name"}))
            self.fields[f"m{n}_email"] = forms.EmailField(label=f"Member {n} email", required=False,
                                                         widget=forms.EmailInput(attrs={"placeholder": "Email", "aria-label": f"Member {n} email"}))
            self.fields[f"m{n}_student_id"] = forms.CharField(label=f"Member {n} KL ID", max_length=20, required=False,
                                                              widget=forms.TextInput(attrs={"placeholder": "KL ID", "aria-label": f"Member {n} KL ID"}))
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")

    def member_rows(self):
        return [(n, self[f"m{n}_name"], self[f"m{n}_email"], self[f"m{n}_student_id"]) for n in self.slots]

    def clean(self):
        from people.finder import clean_id, find
        from people.models import normalise_email

        from .models import Team, TeamMember

        cleaned = super().clean()
        name = " ".join((cleaned.get("team_name") or "").split())
        if name and Team.objects.filter(event=self.event, name__iexact=name).exists():
            self.add_error("team_name", "Another team already has this name.")
        cleaned["team_name"] = name
        members, seen = [], {normalise_email(self.leader.email), (self.leader.student_id or "").lower()} - {None, ""}
        for n in self.slots:
            m = {"name": (cleaned.get(f"m{n}_name") or "").strip(), "email": normalise_email(cleaned.get(f"m{n}_email")) or "",
                 "student_id": clean_id(cleaned.get(f"m{n}_student_id"))}
            if not any(m.values()):
                continue
            if not (m["email"] or m["student_id"]):
                self.add_error(f"m{n}_email", "Give their email or KL ID.")
                continue
            for key in ("email", "student_id"):
                value = m[key].lower()
                if value and value in seen:
                    self.add_error(f"m{n}_{key}", "This person is already in the team (or is you).")
                if value:
                    seen.add(value)
            match = find(email=m["email"], student_id=m["student_id"])
            if match.problem:
                self.add_error(f"m{n}_email", f"{capfirst(match.public_problem)}. Check their email and KL ID.")
            elif match.person and TeamMember.objects.filter(team__event=self.event, registration__person=match.person).exists():
                self.add_error(f"m{n}_email", "This person is already in a team for this event.")
            elif not match.person and not m["name"]:
                self.add_error(f"m{n}_name", "Give their name: they don't have an account yet.")
            members.append(m)
        size = len(members) + 1
        low, high = self.event.team_size_min or 1, self.event.team_size_max or 1
        if not name and (members or low > 1):
            self.add_error("team_name", "Give your team a name.")
        cleaned["solo"] = not name and not members and low <= 1
        if not low <= size <= high:
            raise forms.ValidationError(f"Teams here have {low} to {high} members, including you. This team has {size}.")
        cleaned["members"] = members
        return cleaned
