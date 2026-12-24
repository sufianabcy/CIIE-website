"""The boxes on the pages about rounds, mark sheets and marks."""

from decimal import Decimal

from django import forms

from events.fields import MomentInput, with_a_line

from . import rubric
from .models import STAR_SCALE, Criterion, Round, RubricSettings, marks_for_rating


def plain_number(value):
    """A mark as typed, not as stored: 20 rather than 20.00, 7.5 rather than 7.50."""
    return None if value is None else f"{value.normalize():f}"


# --- For those who prepare the judging ---------------------------------------------------------------


class RoundForm(forms.ModelForm):
    """A round: its name, when the judges give marks, and what they should know. Its mark sheet is a MarkSheet."""

    FOR_JUDGES = ["focus", "suggested_questions", "answers"]
    TO_GO_ON = ["min_total", "key_criterion", "key_min_band", "allow_override"]

    answers = forms.CharField(label="What the judges answer in words", required=False, help_text="One question on each line.",
                              widget=forms.Textarea(attrs={"rows": 3}))
    key_min_band = forms.ChoiceField(label="And that at least", required=False)

    class Meta:
        model = Round
        fields = ["name", "opens_at", "closes_at", "focus", "suggested_questions", "min_total", "key_criterion", "key_min_band",
                  "allow_override", "release_marks_at"]
        labels = {
            "name": "Name of the round", "opens_at": "The judges give marks from", "closes_at": "Until",
            "focus": "What this round is about", "suggested_questions": "What the judges can ask the teams",
            "min_total": "To go on, a team needs at least", "key_criterion": "And it has to be good at",
            "allow_override": "A judge may ask to let a team go on anyway", "release_marks_at": "The teams see their marks from",
        }
        help_texts = {
            "opens_at": "", "closes_at": "Leave both empty if you don't know yet. You can also open and close the round with one press.",
            "focus": "It stands at the top of every mark sheet.", "suggested_questions": "",
            "min_total": "The average of its judges. An admin still decides who goes on.", "key_criterion": "",
            "release_marks_at": "Leave it empty to show them yourself, with one press.",
        }
        widgets = {
            "opens_at": MomentInput, "closes_at": MomentInput, "release_marks_at": MomentInput,
            "focus": forms.Textarea(attrs={"rows": 2}), "suggested_questions": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, for_judges: bool, releases: bool, **kwargs):
        """for_judges: whoever fills this in may also change what the judges see. releases: they may show teams their marks."""
        super().__init__(*args, **kwargs)
        round_ = self.instance
        if not for_judges:
            left_out = [*self.FOR_JUDGES, *self.TO_GO_ON]
        elif not rubric.eliminating(round_.event):
            left_out = self.TO_GO_ON
        else:
            left_out = [] if round_.key_criterion_id or round_.allow_override else self.TO_GO_ON[1:]
        for name in left_out + ([] if releases else ["release_marks_at"]):
            del self.fields[name]
        if "answers" in self.fields:
            self.fields["answers"].initial = "\n".join(rubric.prompts(round_))
        if "min_total" in self.fields:
            self.initial["min_total"] = plain_number(round_.min_total)
        if "key_criterion" in self.fields:
            self.fields["key_criterion"].queryset = round_.criteria.all()
            self.fields["key_min_band"].choices = [("", "—")] + [(band["name"], band["name"]) for band in rubric.bands(round_.event)]

    def clean_name(self):
        name = self.cleaned_data["name"]
        if self.instance.event.rounds.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("There is a round with this name already.")
        return name

    def clean(self):
        cleaned = super().clean()
        opens, closes = cleaned.get("opens_at"), cleaned.get("closes_at")
        if closes and not opens:
            self.add_error("opens_at", "Say when it opens too.")
        elif closes and closes <= opens:
            self.add_error("closes_at", "The round has to close after it opens.")
        if cleaned.get("key_criterion") and not cleaned.get("key_min_band"):
            self.add_error("key_min_band", "Choose how good.")
        return cleaned

    def save(self, commit=True):
        if "answers" in self.cleaned_data:
            self.instance.comment_prompts = [line.strip() for line in self.cleaned_data["answers"].splitlines() if line.strip()]
        return super().save(commit)

    def main(self) -> list:
        return [self[name] for name in ("name", "opens_at", "closes_at")]

    def more(self) -> list:
        """The boxes that most rounds do without."""
        return [field for field in self if field.name not in ("name", "opens_at", "closes_at")]

    @property
    def more_is_open(self) -> bool:
        return any(field.errors for field in self.more())


class LineForm(forms.ModelForm):
    """One line of a mark sheet: what the judges look at, and how many marks it is worth."""

    class Meta:
        model = Criterion
        fields = ["label", "max_marks", "description", "strong_text", "weak_text"]
        labels = {"label": "What they look at", "max_marks": "Out of", "description": "What it means",
                  "strong_text": "A strong team", "weak_text": "A weak team"}
        help_texts = {"description": ""}
        widgets = {"strong_text": forms.Textarea(attrs={"rows": 2}), "weak_text": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["max_marks"] = Decimal(plain_number(self.instance.max_marks) or 10)
        self.fields["max_marks"].widget.attrs.update({"step": "any", "min": "1", "data-line-marks": True})

    def explains(self) -> list:
        return [self[name] for name in ("description", "strong_text", "weak_text")]

    @property
    def is_explained(self) -> bool:
        return any(field.value() or field.errors for field in self.explains())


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


class BaseMarkSheet(BaseCriterionFormSet):
    def save(self, commit=True):
        """New lines come after the ones that are there."""
        last = max((form.instance.position for form in self.initial_forms), default=0)
        for number, form in enumerate(self.extra_forms, start=1):
            form.instance.position = last + number
        return super().save(commit)


def mark_sheet(round_, data=None) -> BaseMarkSheet:
    """The lines of this round's mark sheet, with a few empty ones for a new sheet and one for a sheet that has some."""
    has_lines = bool(round_.pk) and round_.criteria.exists()
    make = forms.inlineformset_factory(Round, Criterion, form=LineForm, formset=BaseMarkSheet, extra=1 if has_lines else 3)
    return make(data, instance=round_, prefix="line")


class SheetsForm(forms.ModelForm):
    """What goes for all the mark sheets of an event, and what makes the best team."""

    all_rounds_count = forms.TypedChoiceField(
        label="Which team is the best one?", coerce=lambda value: value == "True", widget=forms.RadioSelect, choices=[
            (False, with_a_line("The best one in the last round", "The rounds before only say who gets there.")),
            (True, with_a_line("The best one in all rounds together", "You can say how much each round counts."))])

    class Meta:
        model = RubricSettings
        fields = ["guidance", "eliminate_teams", "all_rounds_count"]
        labels = {"guidance": "A note for the judges", "eliminate_teams": "Only some teams go on to the next round"}
        help_texts = {"guidance": "It stands at the top of every mark sheet.",
                      "eliminate_teams": "After a round an admin ticks the teams that go on. Off: every team is in every round."}
        widgets = {"guidance": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rounds = list(self.instance.event.rounds.all())
        if not self.instance.event.has("rounds"):
            del self.fields["eliminate_teams"]
        if len(self.rounds) < 2:
            del self.fields["all_rounds_count"]
            self.rounds = []
        for round_ in self.rounds:
            self.fields[f"share_{round_.pk}"] = forms.IntegerField(
                label=round_.name, required=False, min_value=0, max_value=100,
                initial=None if round_.weight is None else round(round_.weight * 100))

    def shares(self) -> list:
        """The boxes that say how much each round counts, out of 100."""
        return [self[f"share_{round_.pk}"] for round_ in self.rounds]

    def clean(self):
        cleaned = super().clean()
        shares = [cleaned.get(f"share_{round_.pk}") for round_ in self.rounds]
        if cleaned.get("all_rounds_count") and any(share is not None for share in shares) and not any(self[name].errors for name in self.fields):
            together = sum(share or 0 for share in shares)
            if None in shares or together != 100:
                raise forms.ValidationError(f"Together the rounds have to count 100. They count {together} now.")
        return cleaned

    def save(self, commit=True):
        if self.cleaned_data.get("all_rounds_count"):
            for round_ in self.rounds:
                share = self.cleaned_data[f"share_{round_.pk}"]
                round_.weight = None if share is None else Decimal(share) / 100
                round_.save(update_fields=["weight"])
        return super().save(commit)


class ShareOutForm(forms.Form):
    """How many judges look at each team."""

    per_team = forms.TypedChoiceField(label="How many judges look at each team?", coerce=int, widget=forms.RadioSelect)
    every_round = forms.BooleanField(label="In every round, with the same judges", required=False, initial=True)

    def __init__(self, *args, judges: int, rounds: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["per_team"].choices = [(n, n) for n in range(1, min(judges, 5))] + [(judges, f"All {judges}" if judges > 1 else "1")]
        self.fields["per_team"].initial = min(judges, 2)
        if rounds < 2:
            del self.fields["every_round"]


# --- For the judges, and for those who may change marks -----------------------------------------------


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
            label="Remarks", required=False, max_length=2000, initial=assignment.remarks,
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


class ChangeMarksForm(MarksForm):
    """MarksForm plus a required reason (for admins, and organisers who may change marks)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"] = forms.CharField(
            label="Reason (recorded, and shown in the marks Excel)", max_length=500,
            widget=forms.TextInput(attrs={"class": "form-control"}),
        )
