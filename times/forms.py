"""The boxes about when teams are on."""

from datetime import datetime

from django import forms
from django.utils import timezone
from django.utils.formats import date_format

from events.fields import MomentInput

from .models import TeamTime

LONGEST = 240  # minutes for one team
PLACE_LENGTH = TeamTime._meta.get_field("place").max_length


class GiveTimesForm(forms.Form):
    """How all the teams get a time at once."""

    start = forms.DateTimeField(label="When is the first team on?", widget=MomentInput)
    minutes = forms.IntegerField(label="Minutes for each team", min_value=1, max_value=LONGEST, initial=10,
                                 help_text="With the time it takes to change to the next one.")
    places = forms.CharField(label="Where?", widget=forms.Textarea(attrs={"rows": 2}),
                             help_text="One place on each line. With two places, two teams are on at the same time.")
    pause_from = forms.TimeField(label="Break from", required=False, widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"))
    pause_until = forms.TimeField(label="Break until", required=False, widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"))
    mixed = forms.BooleanField(label="Mix the order", required=False, help_text="Off: in the order of the teams' numbers and names.")

    def __init__(self, *args, event, round_=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["start"].initial = (round_ and round_.opens_at) or event.starts_at
        self.fields["pause_from"].one_of_several = self.fields["pause_until"].one_of_several = True
        places = self.fields["places"]
        if event.has("rooms"):
            places.required = False
            places.help_text = "Empty: every team stays in its room, and the judges go to them. Else one place on each line."
        else:
            places.initial = event.venue[:PLACE_LENGTH]

    def clean_places(self) -> list[str]:
        places = {}
        for line in self.cleaned_data["places"].splitlines():
            if name := " ".join(line.split()):
                places.setdefault(name.lower(), name)
        if any(len(name) > PLACE_LENGTH for name in places):
            raise forms.ValidationError(f"A place can have at most {PLACE_LENGTH} letters.")
        return list(places.values())

    def clean(self):
        given = super().clean()
        starts, ends, first = given.get("pause_from"), given.get("pause_until"), given.get("start")
        if bool(starts) != bool(ends):
            self.add_error("pause_until" if starts else "pause_from", "Say when the break starts and when it ends, or leave both empty.")
        elif starts and ends <= starts:
            self.add_error("pause_until", "The break has to end after it starts.")
        elif starts and first:
            day = timezone.localtime(first).date()
            given["pause"] = tuple(timezone.make_aware(datetime.combine(day, at)) for at in (starts, ends))
        return given

    @property
    def how(self) -> dict:
        """The answers, as times.services.give_times takes them."""
        given = self.cleaned_data
        return {"start": given["start"], "minutes": given["minutes"], "places": given["places"], "pause": given.get("pause"), "mixed": given["mixed"]}


class TimeForm(forms.ModelForm):
    """The time of one team."""

    class Meta:
        model = TeamTime
        fields = ["starts_at", "minutes", "place"]
        labels = {"starts_at": "When?", "minutes": "For how many minutes?", "place": "Where?"}
        help_texts = {"place": ""}
        widgets = {"starts_at": MomentInput}

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["minutes"].widget.attrs.update(min=1, max=LONGEST)
        if event.has("rooms"):
            self.fields["place"].help_text = "Empty: the team stays in its room."
        else:
            self.fields["place"].required = True

    def clean_minutes(self):
        minutes = self.cleaned_data["minutes"]
        if not 1 <= minutes <= LONGEST:
            raise forms.ValidationError(f"From 1 to {LONGEST} minutes.")
        return minutes


def _to_pick_from(times) -> list[tuple[str, str]]:
    """[(its number, "10:20 AM, Bright Minds")]. When they aren't all on the same day, the day is there too."""
    several_days = len({timezone.localtime(time.starts_at).date() for time in times}) > 1
    as_words = "D j M, g:i A" if several_days else "g:i A"
    return [(str(time.pk), f"{date_format(timezone.localtime(time.starts_at), as_words)}, {time.team.name}") for time in times]


class MoveForm(forms.Form):
    """Everyone from one team on is later, or earlier."""

    first = forms.ChoiceField(label="From this team on")
    minutes = forms.IntegerField(label="Minutes", min_value=1, max_value=600, initial=10)
    everywhere = forms.BooleanField(label="In the other places too", required=False, initial=True)

    def __init__(self, *args, times, **kwargs):
        super().__init__(*args, **kwargs)
        self.times = {str(time.pk): time for time in times}
        self.fields["first"].choices = _to_pick_from(times)
        # The one that is on now or comes next: by then it is clear how late everything is.
        self.fields["first"].initial = next((pk for pk, time in self.times.items() if not time.is_over), None)
        if len({time.where for time in times}) == 1:
            del self.fields["everywhere"]

    @property
    def first_chosen(self) -> TeamTime:
        return self.times[self.cleaned_data["first"]]


class SwapForm(forms.Form):
    """The other team of a swap."""

    other = forms.ChoiceField(label="Which team?")

    def __init__(self, *args, time, times, **kwargs):
        super().__init__(*args, **kwargs)
        self.times = {str(one.pk): one for one in times if one.pk != time.pk}
        self.fields["other"].choices = [("", "Choose a team"), *_to_pick_from(self.times.values())]

    @property
    def other_chosen(self) -> TeamTime:
        return self.times[self.cleaned_data["other"]]


class PlaceForm(forms.Form):
    """Another name for a place, or another place for everyone who would go there."""

    place = forms.CharField(label="Where are they on now?", max_length=PLACE_LENGTH)

    def clean_place(self):
        return " ".join(self.cleaned_data["place"].split())
