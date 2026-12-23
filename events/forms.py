"""The boxes on the pages that make and change an event. Each page asks one thing. events/services.py saves the answers."""

from django import forms
from django.db.models import Q
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.html import format_html

from .blocks import BLOCKS
from .fields import MomentInput
from .models import ADDED_BY_ORGANISERS, Event, EventKind, Question

LARGEST_TEAM = 20


class KindField(forms.ModelChoiceField):
    """The kinds of event to pick from, each with its one line."""

    widget = forms.RadioSelect

    def label_from_instance(self, kind):
        return format_html("<strong>{}</strong><small>{}</small>", kind.name, kind.summary)


class WhatForm(forms.ModelForm):
    """What is it? The longer text, and the short link of a draft, come once the event is there."""

    class Meta:
        model = Event
        fields = ["title", "kind", "summary", "description", "slug"]
        field_classes = {"kind": KindField}
        widgets = {"kind": forms.RadioSelect, "description": forms.Textarea(attrs={"rows": 6})}
        labels = {"title": "Name of the event", "kind": "Kind of event", "summary": "One short line", "description": "More about it"}
        help_texts = {
            "kind": "", "summary": "It stands under the name in the list of events.",
            "description": "What people will do there, what to bring, and who to ask.",
            "slug": "The end of the event's own address. It can't change once the event is on the website.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        event = self.instance
        if event.pk is None:
            del self.fields["description"], self.fields["slug"]
        elif event.status != Event.Status.DRAFT:
            del self.fields["kind"], self.fields["slug"]
        if "kind" in self.fields:
            its_own = [event.kind.pk] if event.pk else []
            self.fields["kind"].queryset = EventKind.objects.filter(Q(is_offered=True) | Q(pk__in=its_own))


class WhenForm(forms.ModelForm):
    """When and where? The end fills in by itself for a kind of event that usually takes the same time."""

    class Meta:
        model = Event
        fields = ["starts_at", "ends_at", "venue"]
        labels = {"starts_at": "Starts", "ends_at": "Ends", "venue": "Place"}
        help_texts = {"venue": "Leave it empty if you don't know it yet."}
        widgets = {"starts_at": MomentInput, "ends_at": MomentInput}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if hours := self.instance.kind.hours:
            self.fields["ends_at"].widget.attrs.update({"data-hours-after": "id_starts_at", "data-hours": hours})

    def clean(self):
        starts, ends = self.cleaned_data.get("starts_at"), self.cleaned_data.get("ends_at")
        if starts and ends and ends <= starts:
            self.add_error("ends_at", "The event must end after it starts.")
        return self.cleaned_data


class WhoForm(forms.ModelForm):
    """Who can come? An event without sign-up, or without teams, has fewer boxes here."""

    SIGNUP = ("registration_enabled", "registration_opens_at", "registration_closes_at")
    TEAMS = ("team_size_min", "team_size_max")

    registration_enabled = forms.TypedChoiceField(label="Who gets a place?", widget=forms.RadioSelect, coerce=lambda answer: answer == "yes")
    team_size_min = forms.IntegerField(label="Smallest team", min_value=1, max_value=LARGEST_TEAM, help_text="1 if someone may come alone.")
    team_size_max = forms.IntegerField(label="Largest team", min_value=1, max_value=LARGEST_TEAM, help_text="Everyone in the team, with its leader.")

    class Meta:
        model = Event
        fields = ["registration_enabled", "registration_opens_at", "registration_closes_at", "team_size_min", "team_size_max"]
        widgets = {"registration_opens_at": MomentInput, "registration_closes_at": MomentInput}
        labels = {"registration_opens_at": "Sign-up opens", "registration_closes_at": "Sign-up closes"}
        help_texts = {"registration_opens_at": "Empty: as soon as the event is on the website.",
                      "registration_closes_at": "Empty: when the event is over."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        event = self.instance
        self.fields["registration_enabled"].choices = [("yes", event.who_signs_up), ("no", ADDED_BY_ORGANISERS)]
        self.initial["registration_enabled"] = "yes" if event.registration_enabled else "no"
        for name in (() if event.has("signup") else self.SIGNUP) + (() if event.has("teams") else self.TEAMS):
            del self.fields[name]

    def clean(self):
        answers = self.cleaned_data
        opens, closes = answers.get("registration_opens_at"), answers.get("registration_closes_at")
        if opens and closes and closes <= opens:
            self.add_error("registration_closes_at", "Sign-up must close after it opens.")
        if opens and opens >= self.instance.ends_at:
            self.add_error("registration_opens_at", "Sign-up must open before the event is over.")
        smallest, largest = answers.get("team_size_min"), answers.get("team_size_max")
        if smallest and largest and largest < smallest:
            self.add_error("team_size_max", "The largest team can't be smaller than the smallest.")
        return answers


class SendBackForm(forms.Form):
    note = forms.CharField(label="What has to change first?", max_length=500, widget=forms.Textarea(attrs={"rows": 3}))


class CancelForm(forms.Form):
    """Everyone who signed up can hear about it by email, with a line from the organisers."""

    email = forms.BooleanField(required=False, initial=True, help_text="It goes out in the next minutes.")
    note = forms.CharField(label="Anything to add?", max_length=500, required=False, widget=forms.Textarea(attrs={"rows": 3}),
                           help_text="For example why, or when it takes place instead.")

    def __init__(self, *args, have_a_place: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].label = f"Email the {have_a_place} people who have a place" if have_a_place > 1 else "Email the one person who has a place"
        if not have_a_place:
            self.fields.clear()


class BlocksForm(forms.Form):
    """A switch for each thing that an event can have. on: the ones to show switched on."""

    kl_only = forms.BooleanField(label="KL students only", help_text="Off: people from other colleges can sign up too.", required=False)

    def __init__(self, *args, on, **kwargs):
        super().__init__(*args, **kwargs)
        for name, block in BLOCKS.items():
            help_text = block.help if block.ready else f"{block.help} The website learns this later."
            self.fields[name] = forms.BooleanField(label=block.label, help_text=help_text, initial=name in on, required=False)

    def switches(self) -> list:
        return [self[name] for name in BLOCKS]

    @property
    def names(self) -> list[str]:
        return [name for name in BLOCKS if self.cleaned_data[name]]


class KindForm(BlocksForm, forms.ModelForm):
    """A kind of event: its name, and what a new event of this kind starts with."""

    hours = forms.IntegerField(
        label="How many hours does it usually take?", min_value=1, max_value=99, required=False,
        help_text="Then the end of a new event fills in by itself. Leave it empty when every event is different.")
    is_offered = forms.BooleanField(label="Offer it for new events", help_text="Off: nobody can pick it any more. Its events stay.", required=False)

    class Meta:
        model = EventKind
        fields = ["name", "summary", "hours", "kl_only", "is_offered"]
        labels = {"name": "Name", "summary": "One short line"}
        help_texts = {"summary": "It stands under the name when someone makes a new event."}


class QuestionForm(forms.ModelForm):
    options = forms.CharField(label="The answers to pick from", required=False, widget=forms.Textarea(attrs={"rows": 5}), help_text="One on each line.")

    class Meta:
        model = Question
        fields = ["label", "kind", "options", "help_text", "required", "is_hidden"]
        labels = {"label": "The question", "kind": "What kind of answer?", "help_text": "A hint under it", "required": "Everyone has to answer it",
                  "is_hidden": "Hide it"}
        help_texts = {"is_hidden": "Nobody is asked any more. The answers so far stay in the Excel files."}
        widgets = {"kind": forms.RadioSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["options"] = "\n".join(map(str, self.instance.options))
        if not self.instance.pk:
            del self.fields["is_hidden"]

    def clean_options(self) -> list[str]:
        lines = [line.strip() for line in self.cleaned_data["options"].splitlines()]
        return [line for line in lines if line] if self.cleaned_data.get("kind") in Question.CHOICE_KINDS else []


class ReportForm(forms.ModelForm):
    """What the report says besides its numbers. The year and the time are filled in from the day of the event."""

    class Meta:
        model = Event
        fields = ["unit", "academic_year", "time_slot", "faculty_in_charge_name", "faculty_in_charge_id", "student_lead_name",
                  "student_lead_id", "report_status"]
        labels = {"unit": "Organising unit", "time_slot": "Time", "report_status": "How far is the report?"}
        widgets = {"report_status": forms.RadioSelect}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        event = self.instance
        starts, ends = timezone.localtime(event.starts_at), timezone.localtime(event.ends_at)
        first = starts.year if starts.month >= 6 else starts.year - 1  # a new academic year starts in June
        self.initial["academic_year"] = event.academic_year or f"{first}-{(first + 1) % 100:02}"
        self.initial["time_slot"] = event.time_slot or f"{date_format(starts, 'g:i A')} to {date_format(ends, 'g:i A')}"
