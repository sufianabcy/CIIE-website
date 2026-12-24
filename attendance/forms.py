"""The boxes on the pages about who came. attendance/services.py saves what is typed."""

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from events.fields import MomentInput
from hackathon.models import Room

from .models import Presence

How = Presence.How
MOST_TAKERS = 100  # accounts made at a time


class AddSomeoneForm(forms.Form):
    """Someone who came and isn't on the list. Whoever is on the website already needs no name here."""

    kind = forms.ChoiceField(
        label="Who is this?", widget=forms.RadioSelect, initial=How.WALK_IN,
        choices=[(How.WALK_IN, "Never registered (walk-in)"),
                 (How.MANUAL_ADD, "Says they registered, but their pass won't scan or can't be found")],
    )
    kl_id_or_email = forms.CharField(label="KL ID or email", max_length=200, widget=forms.TextInput(attrs={"autocapitalize": "off", "autocomplete": "off"}))
    name = forms.CharField(label="Full name", max_length=150, required=False, help_text="Only if they are new on this website.")
    phone = forms.CharField(label="Phone", max_length=20, required=False)

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        if not event.has("pass"):
            del self.fields["kind"]  # it tells a pass that won't scan from someone new

    def clean_kl_id_or_email(self):
        typed = self.cleaned_data["kl_id_or_email"]
        if "@" in typed:
            try:
                validate_email(typed)
            except ValidationError:
                raise ValidationError("Enter a KL ID or a valid email address.") from None
        return typed

    def who(self) -> dict:
        """What was typed, as services.add_someone() takes it."""
        data = self.cleaned_data
        return {"email" if "@" in data["kl_id_or_email"] else "kl_id": data["kl_id_or_email"], "name": data["name"], "phone": data["phone"],
                "how": data.get("kind", How.WALK_IN)}


class ListForm(forms.Form):
    """One more list for the whole event."""

    name = forms.CharField(label="What is it for?", max_length=100, widget=forms.TextInput(attrs={"placeholder": "After lunch"}),
                           error_messages={"required": "Give the list a name, such as After lunch."})
    starts_at = forms.DateTimeField(label="From when", required=False, widget=MomentInput(),
                                    help_text="The page opens this list by itself around then. Leave it empty if you don't know yet.")


def _rooms(**kwargs) -> forms.ModelMultipleChoiceField:
    return forms.ModelMultipleChoiceField(queryset=Room.objects.none(), widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}), **kwargs)


class LinksForm(forms.Form):
    """Links for the classrooms of an event."""

    name = forms.CharField(label="Session name", max_length=100, initial="Attendance", help_text="For example Morning check or Round 2 start.",
                           widget=forms.TextInput(attrs={"class": "form-control"}))
    rooms = _rooms(label="Classrooms", help_text="One link is made for each classroom you tick.")
    opens_at = forms.DateTimeField(label="Opens", required=False, help_text="Empty: now.", widget=MomentInput(attrs={"class": "form-control"}))
    minutes = forms.IntegerField(label="Link valid for (minutes)", min_value=1, max_value=24 * 60, initial=60,
                                 widget=forms.NumberInput(attrs={"class": "form-control", "style": "max-width:8rem"}))

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rooms"].queryset = event.rooms.all()


class TakersForm(forms.Form):
    """New accounts for the people who take attendance."""

    names = forms.CharField(label="Names (one per line)", widget=forms.Textarea(attrs={"rows": 4, "class": "form-control"}),
                            error_messages={"required": "Type at least one name."},
                            help_text="One account is made for each name, with a login ID and a password made by the portal.")
    rooms = _rooms(label="Classrooms they take attendance in", required=False, help_text="They see and mark only these classrooms.")
    days = forms.IntegerField(label="Password valid for (days)", min_value=1, max_value=60, initial=7,
                              widget=forms.NumberInput(attrs={"class": "form-control", "style": "max-width:8rem"}))

    def __init__(self, *args, event, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rooms"].queryset = event.rooms.all()

    def clean_names(self):
        names = [" ".join(line.split()) for line in self.cleaned_data["names"].splitlines() if line.strip()]
        if len(names) > MOST_TAKERS:
            raise ValidationError(f"At most {MOST_TAKERS} at a time.")
        if any(len(name) > 150 for name in names):
            raise ValidationError("A name is longer than 150 characters.")
        return names
