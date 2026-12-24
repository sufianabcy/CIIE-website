"""The boxes on the pages that prepare the judging (judging_views.py)."""

from decimal import Decimal

from django import forms

from events.fields import MomentInput
from judging import rubric
from judging.models import Criterion, Round, RubricSettings

from .forms import BaseCriterionFormSet, plain_number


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
    """What goes for all the mark sheets of an event."""

    class Meta:
        model = RubricSettings
        fields = ["guidance", "eliminate_teams"]
        labels = {"guidance": "A note for the judges", "eliminate_teams": "Only some teams go on to the next round"}
        help_texts = {"guidance": "It stands at the top of every mark sheet.",
                      "eliminate_teams": "After a round an admin ticks the teams that go on. Off: every team is in every round."}
        widgets = {"guidance": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.event.has("rounds"):
            del self.fields["eliminate_teams"]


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
