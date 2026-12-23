"""The boxes where somebody starts a team and names the people in it."""

from django import forms
from django.utils.html import format_html

from people.finder import id_or_email

from .selectors import teams_in_order
from .services import size_limits


class TeammateForm(forms.Form):
    """One teammate: their KL ID or email, and their name in case they are new to the website."""

    who = forms.CharField(label="KL ID or email", max_length=254)
    name = forms.CharField(label="Name, if they are new here", max_length=150, required=False)

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        who, name = self.fields["who"], self.fields["name"]
        if event.needs_kl_ids:
            who.label = "KL ID"
        who.error_messages["required"] = f"Give their {who.label}."
        who.widget.attrs.update(autocomplete="off", autocapitalize="off", spellcheck="false")
        name.widget.attrs["autocomplete"] = "off"

    def clean_who(self):
        return id_or_email(self.cleaned_data["who"])

    @property
    def teammate(self) -> dict:
        """The person, as teams.signup takes them; nothing for a line that was left empty."""
        return {**self.cleaned_data["who"], "name": self.cleaned_data["name"]} if self.cleaned_data else {}

    def show(self, problem) -> None:
        """Show what a TeamError says next to the box it is about."""
        self.add_error(problem.box or "who", str(problem))


class NewTeamForm(forms.Form):
    """A team and its people, as its leader types them."""

    name = forms.CharField(label="Name of your team", max_length=150)

    def __init__(self, data=None, *, event, **kwargs):
        super().__init__(data, prefix="team", **kwargs)
        self.low, self.high = size_limits(event)
        self.most = self.high - 1  # the leader is in the team too
        lines = forms.formset_factory(TeammateForm, extra=min(max(self.low - 1, 1), self.most), max_num=self.most, absolute_max=self.most)
        self.lines = lines(data, prefix="mates", form_kwargs={"event": event})

    @property
    def how_many(self) -> str:
        size = f"{self.low}" if self.low == self.high else f"{self.low} to {self.high}"
        return f"A team has {size} people, with you."

    def is_valid(self):
        return all([super().is_valid(), self.lines.is_valid()])

    @property
    def teammates(self) -> list[dict]:
        return [line.teammate for line in self._named]

    @property
    def _named(self) -> list[TeammateForm]:
        return [line for line in self.lines if line.teammate]

    def show(self, problem) -> None:
        """Show what a TeamError says next to the boxes it is about."""
        named = self._named
        for n, wrong in problem.lines.items():
            named[n].show(wrong)
        if not problem.lines:
            self.add_error(problem.box if problem.box in self.fields else None, str(problem))


class SignUpTeamForm(NewTeamForm):
    """The same for someone who signs up. They may come without a team too, unless everybody here comes alone, or at a hackathon
    whose teams have more than one person."""

    lead = forms.ChoiceField(label="Do you have a team?", widget=forms.RadioSelect, choices=[
        ("yes", format_html("<strong>I lead a team</strong><small>Name it and add your teammates. They get a place too, and an email.</small>")),
        ("no", format_html("<strong>Not yet, or I don't lead it</strong><small>You get a place on your own. A leader can add you, or you start a team later.</small>")),
    ])
    field_order = ["lead", "name"]

    def __init__(self, data=None, *, event, **kwargs):
        super().__init__(data, event=event, **kwargs)
        if not self.most or event.is_hackathon and self.low > 1:
            del self.fields["lead"]
        if self.alone:
            self.fields["name"].required = False

    @property
    def alone(self) -> bool:
        return "lead" in self.fields and self["lead"].value() == "no"

    def is_valid(self):
        return forms.Form.is_valid(self) if self.alone else super().is_valid()


class WhichTeamForm(forms.Form):
    """Where some people go: a team that is here already, or a new one."""

    team = forms.ChoiceField(label="A team that is here already", required=False)
    new_name = forms.CharField(label="Or a new team with this name", max_length=150, required=False)

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.teams = {str(team.pk): team for team in teams_in_order(event)}
        self.fields["team"].choices = [("", "Choose a team"), *((pk, self._label(team)) for pk, team in self.teams.items())]
        self.fields["new_name"].widget.attrs["autocomplete"] = "off"
        for field in self.fields.values():
            field.one_of_several = True
        if not self.teams:
            del self.fields["team"]
            self.fields["new_name"].label = "Name of the new team"

    @staticmethod
    def _label(team) -> str:
        return f"{team.name} ({team.size} {'person' if team.size == 1 else 'people'})"

    @property
    def team_chosen(self):
        return self.teams.get(self.cleaned_data.get("team"))

    def show(self, problem) -> None:
        """Show what a TeamError says, next to the box it is about."""
        self.add_error("new_name" if problem.box == "name" else None, str(problem))
