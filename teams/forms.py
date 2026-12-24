"""The boxes about teams: where somebody starts one and names the people in it, and where the organisers say how teams work."""

import csv
import re

from django import forms
from django.db.models import Count
from django.utils.html import format_html

from events.fields import MomentInput
from people.finder import id_or_email
from people.models import Person

from .models import Problem, Room, Team, TeamRules, clean_room_code, clean_team_number, parse_room_code
from .selectors import find_team, rules_of, teams_in_order

LARGEST_TEAM = 20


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
        rules = rules_of(event)
        self.low, self.size = rules.smallest, rules.size
        self.most = rules.largest - 1  # the leader is in the team too
        lines = forms.formset_factory(TeammateForm, extra=min(max(self.low - 1, 1), self.most), max_num=self.most, absolute_max=self.most)
        self.lines = lines(data, prefix="mates", form_kwargs={"event": event})

    @property
    def how_many(self) -> str:
        return f"A team has {self.size} people, with you."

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


class IdeaForm(forms.ModelForm):
    """What a team wants to do, as somebody in it writes it down."""

    project_description = forms.CharField(
        label="What is it about?", max_length=5000, required=False, widget=forms.Textarea(attrs={"rows": 6}),
        help_text="A few sentences are enough: what the problem is, and how you solve it.")

    class Meta:
        model = Team
        fields = ["project_title", "project_description", "link"]
        labels = {"link": "Link to your slides"}
        help_texts = {
            "link": "Put them on Google Drive or another website. Share them with “Anyone with the link”, or the judges can't open them.",
        }
        widgets = {"link": forms.URLInput(attrs={"placeholder": "https://"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        title = self.fields["project_title"]
        title.label, title.required = "Name of your project" if self.instance.event.is_hackathon else "Name of your idea", True

    @property
    def idea(self) -> dict:
        """The answers, as teams.ideas takes them."""
        given = self.cleaned_data
        return {"title": given["project_title"], "words": given["project_description"], "link": given["link"]}


# --- For the organisers -------------------------------------------------------------------------


class NewEmptyTeamForm(forms.Form):
    """The name of a team that an organiser makes. The people in it are ticked on the same page."""

    name = forms.CharField(label="Name of the team", max_length=150)


class TeamForm(forms.ModelForm):
    """A team, without the people in it and what they work on. What the event doesn't have isn't asked."""

    class Meta:
        model = Team
        fields = ["name", "number", "room", "mentor", "mentor_name"]
        labels = {"name": "Name", "number": "Number", "mentor": "Mentor (a faculty member of this event)",
                  "mentor_name": "Or a mentor without an account"}
        help_texts = {"number": "Each team has its own. Leave it empty when your teams have no numbers."}

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.event = event
        if event.has("rooms"):
            self.fields["room"].queryset = event.rooms.all()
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
        if find_team(self.instance.event, name) not in (None, self.instance):
            raise forms.ValidationError("Another team already has this name.")
        return name

    def clean_number(self):
        number = clean_team_number(self.cleaned_data.get("number"))
        if number and self.instance.event.teams.filter(number=number).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another team already has this number.")
        return number


class TeamWorkForm(IdeaForm):
    """What a team works on, as an organiser writes it down. They can give it any problem, even a full one."""

    class Meta(IdeaForm.Meta):
        fields = ["problem", *IdeaForm.Meta.fields, "category"]
        labels = {"link": "Link to the slides"}
        help_texts = {"problem": "", "link": "", "category": "If you sort the teams into groups, like Health or Farming."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        event, title = self.instance.event, self.fields["project_title"]
        title.label, title.required = "Name of the project" if event.is_hackathon else "Name of the idea", False
        self.fields["project_description"].help_text = ""
        if event.has("problems"):
            self.fields["problem"].queryset, self.fields["problem"].empty_label = event.problems.all(), "None yet"
        else:
            del self.fields["problem"]

    @property
    def work(self) -> dict:
        """The answers, as teams.ideas.change_work takes them."""
        given = self.cleaned_data
        return {"problem": given.get("problem", self.instance.problem), "category": given["category"], **self.idea}


class RoomForm(forms.ModelForm):
    """A room is known by its number: the block and the floor are read from it."""

    class Meta:
        model = Room
        fields = ["name", "capacity"]
        labels = {"capacity": "How many teams fit?"}
        help_texts = {"capacity": "Empty: as many as like."}

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.event = event

    def clean_name(self):
        name = clean_room_code(self.cleaned_data["name"])
        if not parse_room_code(name):
            raise forms.ValidationError("Use a room number like L502: the block letters, then the floor, then the two-digit room.")
        if self.instance.event.rooms.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(f"There is already a room {name} in this event.")
        return name


class WhichRoomForm(forms.Form):
    """Where some teams go: one of the rooms, or none."""

    room = forms.ChoiceField(label="Which room?")

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.rooms = {str(room.pk): room for room in event.rooms.annotate(taken=Count("teams")).order_by("block", "floor", "name")}
        self.fields["room"].choices = [("", "Choose a room"), *((pk, self._label(room)) for pk, room in self.rooms.items()), ("none", "No room")]

    @staticmethod
    def _label(room) -> str:
        most = f" of {room.capacity}" if room.capacity else ""
        return f"{room} ({room.taken}{most} {'team' if (room.capacity or room.taken) == 1 else 'teams'})"

    @property
    def room_chosen(self) -> Room | None:
        return self.rooms.get(self.cleaned_data["room"])


class TeamSizeForm(forms.ModelForm):
    """How big a team is. It is a part of the page Who can come."""

    smallest = forms.IntegerField(label="Smallest team", min_value=1, max_value=LARGEST_TEAM, help_text="1 if someone may come alone.")
    largest = forms.IntegerField(label="Largest team", min_value=1, max_value=LARGEST_TEAM, help_text="Everyone in the team, with its leader.")

    class Meta:
        model = TeamRules
        fields = ["smallest", "largest"]

    def clean(self):
        smallest, largest = self.cleaned_data.get("smallest"), self.cleaned_data.get("largest")
        if smallest and largest and largest < smallest:
            self.add_error("largest", "The largest team can't be smaller than the smallest.")
        return self.cleaned_data


class TeamRulesForm(TeamSizeForm):
    """Everything about how teams work at an event. What doesn't mean anything there isn't asked."""

    class Meta(TeamSizeForm.Meta):
        fields = ["smallest", "largest", "people_make_teams", "problems_from", "ideas_until"]
        labels = {"people_make_teams": "People make their own teams", "problems_from": "Teams see the problems from"}
        help_texts = {
            "people_make_teams": "Off: only the organisers put people in teams. Teams also lock by themselves once the judges have theirs.",
            "problems_from": "Empty: right away. Until then only the organisers see them.",
        }
        widgets = {"problems_from": MomentInput, "ideas_until": MomentInput}

    def __init__(self, *args, may_lock: bool, **kwargs):
        super().__init__(*args, **kwargs)
        event = self.instance.event
        if not may_lock:
            del self.fields["people_make_teams"]
        if not event.has("problems"):
            del self.fields["problems_from"]
        does = [words for block, words in {"problems": "pick a problem", "ideas": "send in their idea"}.items() if event.has(block)]
        if does:
            self.fields["ideas_until"].label = f"Teams can {' and '.join(does)} until"
            self.fields["ideas_until"].help_text = "Empty: until the event is over. After that only the organisers can change it."
        else:
            del self.fields["ideas_until"]

    def clean(self):
        starts, ends = self.cleaned_data.get("problems_from"), self.cleaned_data.get("ideas_until")
        if starts and starts >= (ends or self.instance.event.ends_at):
            self.add_error("problems_from", "Teams need some time to pick one before the last moment.")
        return super().clean()


class ProblemForm(forms.ModelForm):
    class Meta:
        model = Problem
        fields = ["title", "details", "most_teams"]
        labels = {"title": "The problem", "details": "More about it", "most_teams": "How many teams can pick it?"}
        help_texts = {"title": "In one line.", "details": "What teams need to know to start.", "most_teams": "Empty: as many as like."}
        widgets = {"details": forms.Textarea(attrs={"rows": 6})}

    def clean_most_teams(self):
        most = self.cleaned_data["most_teams"]
        if most == 0:
            raise forms.ValidationError("At least 1, or leave it empty.")
        return most


IN_FRONT = re.compile(r"^(?:\d{1,3}[.)]|[-•*])\s+")  # the number or the dot that a line of a list starts with


class ProblemsForm(forms.Form):
    """A whole list of problems at once."""

    lines = forms.CharField(label="The problems", widget=forms.Textarea(attrs={"rows": 10}),
                            help_text="One on each line. You can also copy two columns from Excel: the problem, and more about it.")

    def clean_lines(self) -> list[tuple[str, str]]:
        """[(title, more words)], as teams.ideas takes them."""
        text = self.cleaned_data["lines"]
        # Excel copies cells with a tab between them, and puts quotes around one that has lines of its own.
        rows = csv.reader(text.splitlines(keepends=True), delimiter="\t") if "\t" in text else ([line] for line in text.splitlines())
        problems = [self._problem([cell.strip() for cell in row]) for row in rows]
        return [problem for problem in problems if problem[0]]

    @staticmethod
    def _problem(cells) -> tuple[str, str]:
        if len(cells) > 1 and cells[0].strip(".)").isdigit():
            cells = cells[1:]  # a column that only counts
        title, *more = [*filter(None, cells)] or [""]
        title = " ".join(IN_FRONT.sub("", title).split())
        most = Problem._meta.get_field("title").max_length
        if len(title) > most:  # the whole of it goes below a shorter title
            return f"{title[:most - 1].rsplit(' ', 1)[0]}…", "\n".join([title, *more])
        return title, "\n".join(more)
