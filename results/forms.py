"""The boxes on the page that chooses the winners."""

from django import forms


class PrizeForm(forms.Form):
    """One prize, and who gets it. winners: the choices for that."""

    name = forms.CharField(label="Prize", max_length=100, required=False)
    winner = forms.ChoiceField(label="Who gets it", required=False)

    def __init__(self, *args, winners, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["winner"].choices = [("", "Nobody yet"), *winners]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("winner") and not cleaned.get("name"):
            self.add_error("name", "Give this prize a name.")
        return cleaned


class BasePrizes(forms.BaseFormSet):
    def clean(self):
        seen = set()
        for form in self.forms:
            prize = (form.cleaned_data.get("name"), form.cleaned_data.get("winner")) if form.is_valid() else ("", "")
            if prize[1] and prize in seen:
                form.add_error("winner", "They have this prize already.")
            seen.add(prize)

    @property
    def chosen(self) -> list[tuple[str, str]]:
        """[(the name of a prize, who gets it)], without the prizes that nobody gets."""
        return [(form.cleaned_data["name"], form.cleaned_data["winner"]) for form in self.forms if form.cleaned_data.get("winner")]


Prizes = forms.formset_factory(PrizeForm, formset=BasePrizes, extra=0, max_num=50)
