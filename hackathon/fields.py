"""Student and faculty detail fields for an event: the built-in ones (stored on the person) and custom ones.

One definition drives the edit forms, the import's column matching and row checks, and the exports.
"""

import datetime
import re
from decimal import Decimal, InvalidOperation

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils.text import capfirst

from people.finder import Found, find_or_create, taken_by
from people.models import normalise_email

from .models import FieldDefinition, PersonDetails

K = FieldDefinition.Kind
# key, label, type, person attribute
BUILTINS = {
    "student": [
        ("name", "Name", K.TEXT, "full_name"),
        ("email", "Email", K.EMAIL, "email"),
        ("phone", "Phone", K.PHONE, "phone"),
        ("student_id", "KL ID", K.TEXT, "student_id"),
        ("institution", "College", K.TEXT, "institution"),  # only where people from other colleges take part
        ("branch", "Branch", K.TEXT, "branch"),
        ("year", "Year", K.TEXT, "year_of_study"),
    ],
    "faculty": [
        ("name", "Name", K.TEXT, "full_name"),
        ("email", "Email", K.EMAIL, "email"),
        ("employee_id", "Employee ID", K.TEXT, "employee_id"),
        ("designation", "Designation", K.TEXT, "designation"),
        ("department", "Department", K.TEXT, "branch"),
        ("phone", "Phone", K.PHONE, "phone"),
    ],
}
ATTR = {applies: {key: attr for key, _, _, attr in rows} for applies, rows in BUILTINS.items()}
CLASH = "Not saved: someone else already uses that email, KL ID or employee ID (or this was just saved twice). Check and try again."


def ensure_fields(event, applies_to):
    """The fields for students or faculty at this event, creating the built-in ones the first time."""
    existing = set(FieldDefinition.objects.filter(event=event, applies_to=applies_to, builtin__gt="").values_list("builtin", flat=True))
    for i, (key, label, kind, _) in enumerate(BUILTINS[applies_to]):
        if key not in existing and not (key == "institution" and event.needs_kl_ids):
            FieldDefinition.objects.get_or_create(
                event=event, applies_to=applies_to, key=key,
                defaults=dict(label=label, kind=kind, builtin=key, position=i, required=key in ("name", "email")),
            )
    return list(FieldDefinition.objects.filter(event=event, applies_to=applies_to))


def custom_values(event, person) -> dict:
    if person is None or person.pk is None:
        return {}  # someone being added: nothing saved yet
    row = PersonDetails.objects.filter(event=event, person=person).first()
    return row.values if row else {}


def value_of(defn, person, values):
    if defn.builtin:
        return getattr(person, ATTR[defn.applies_to][defn.builtin], "") or ""
    return values.get(defn.key, "")


def display(defn, value) -> str:
    if value in (None, ""):
        return ""
    if defn.kind == K.YES_NO:
        return "Yes" if value in (True, "yes") else "No"
    return str(value)


def details_of(event, person) -> list[tuple[str, str]]:
    """What this event knows about someone who takes part, besides their name: [(label, value)]."""
    values = custom_values(event, person)
    return [(d.label, display(d, value_of(d, person, values))) for d in ensure_fields(event, "student") if d.builtin != "name"]


# --- Checking one value (forms and imports share this) ---------------------------------


def clean_value(defn, raw):
    """(value, error). raw is a string, number, bool or date from a form or an Excel cell."""
    if isinstance(raw, str):
        raw = raw.strip()
    if raw in (None, ""):
        if defn.required or defn.always_required:
            return None, "required, but empty"
        return "", ""
    text = str(raw).strip()
    if isinstance(raw, float) and raw.is_integer():
        text = str(int(raw))
    if defn.kind == K.EMAIL:
        try:
            validate_email(text)
        except ValidationError:
            return None, f"\"{text}\" is not a valid email"
        return normalise_email(text), ""
    if defn.kind == K.PHONE:
        digits = re.sub(r"\D", "", text)
        if not 10 <= len(digits) <= 15:
            return None, f"\"{text}\" is not a phone number (10 to 15 digits)"
        return text, ""
    if defn.kind == K.NUMBER:
        try:
            number = Decimal(text)
        except InvalidOperation:
            return None, f"\"{text}\" is not a number"
        return float(number) if number != number.to_integral_value() else int(number), ""
    if defn.kind == K.DATE:
        if isinstance(raw, (datetime.date, datetime.datetime)):
            return (raw.date() if isinstance(raw, datetime.datetime) else raw).isoformat(), ""
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"):
            try:
                return datetime.datetime.strptime(text, fmt).date().isoformat(), ""
            except ValueError:
                pass
        return None, f"\"{text}\" is not a date (use 2026-12-04 or 04/12/2026)"
    if defn.kind == K.YES_NO:
        word = text.lower()
        if word in ("yes", "y", "true", "1"):
            return "yes", ""
        if word in ("no", "n", "false", "0"):
            return "no", ""
        return None, f"\"{text}\" is not yes or no"
    if defn.kind == K.CHOICE:
        match = next((c for c in defn.choices if c.lower() == text.lower()), None)
        if match is None:
            return None, f"\"{text}\" is not one of: {', '.join(defn.choices)}"
        return match, ""
    return text, ""


# --- Forms --------------------------------------------------------------------------------


def form_field(defn):
    common = {"label": defn.label, "required": defn.required or defn.always_required}
    if defn.kind == K.LONG_TEXT:
        return forms.CharField(widget=forms.Textarea(attrs={"rows": 3, "class": "form-control"}), **common)
    if defn.kind == K.NUMBER:
        return forms.DecimalField(widget=forms.NumberInput(attrs={"class": "form-control"}), **common)
    if defn.kind == K.EMAIL:
        return forms.EmailField(widget=forms.EmailInput(attrs={"class": "form-control"}), **common)
    if defn.kind == K.DATE:
        return forms.DateField(widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}), **common)
    if defn.kind == K.YES_NO:
        return forms.ChoiceField(choices=[("", "—"), ("yes", "Yes"), ("no", "No")], widget=forms.Select(attrs={"class": "form-select"}), **common)
    if defn.kind == K.CHOICE:
        return forms.ChoiceField(choices=[("", "—")] + [(c, c) for c in defn.choices], widget=forms.Select(attrs={"class": "form-select"}), **common)
    return forms.CharField(max_length=300, widget=forms.TextInput(attrs={"class": "form-control"}), **common)


def _for_admins(person) -> dict[str, str]:
    """{built-in detail: why only an admin changes it}. The email and the KL ID decide who can sign in as someone."""
    locked = {"email": "Only admins can change an email."}
    if person.is_kl_verified:
        locked["student_id"] = "They proved this KL ID with a code, so only admins can change it."
    elif person.is_staff or person.is_faculty or person.jobs.exists():
        locked["student_id"] = "They help at events, so only admins can change their KL ID."
    return locked


class DetailsForm(forms.Form):
    """One person's details for one event, as the field definitions say: change them (save_to), or, with no
    person given, add someone (find_or_add)."""

    def __init__(self, *args, event, applies_to, person=None, by_admin=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.event, self.applies_to, self.person = event, applies_to, person
        self.definitions = ensure_fields(event, applies_to)
        values = custom_values(event, person) if person else {}
        locked = {} if person is None or by_admin else _for_admins(person)
        for d in self.definitions:
            field = form_field(d)
            if d.builtin in locked:
                field.disabled, field.help_text = True, locked[d.builtin]
            if person is not None:
                field.initial = value_of(d, person, values)
            if applies_to == "student" and d.builtin in ("email", "student_id") and person is None:
                field.required, field.one_of_several = False, True
                if d.builtin == "email":
                    field.help_text = "Not needed with a KL ID: they then sign in with ID@kluniversity.in."
            self.fields[f"f_{d.key}"] = field

    def clean(self):
        cleaned = super().clean()
        adding = self.person is None
        # A student added by KL ID signs in with their KL email, so no email is needed.
        by_kl_id = adding and self.applies_to == "student" and bool(cleaned.get("f_student_id"))
        for d in self.definitions:
            name = f"f_{d.key}"
            if name in self.errors or self.fields[name].disabled:
                continue
            given = cleaned.get(name)
            if d.builtin == "email" and adding and self.applies_to == "student" and not given:
                if not by_kl_id:
                    self.add_error(name, "Give their email or their KL ID.")
                continue
            value, error = clean_value(d, given)
            if error:
                self.add_error(name, error[0].upper() + error[1:] + ".")
                continue
            cleaned[name] = value
            if d.builtin in ("email", "student_id", "employee_id") and not adding and name in self.changed_data:
                other = taken_by(d.builtin, value, besides=self.person)
                if other:
                    self.add_error(name, f"Someone already uses this {d.label}: {other.display_name} ({other.get_kind_display()}).")
        return cleaned

    def who(self) -> dict:
        """What was typed about the person themselves, as find_or_create() takes it."""
        given = {ATTR[d.applies_to][d.builtin]: self.cleaned_data.get(f"f_{d.key}") or "" for d in self.definitions if d.builtin}
        return {"name": given.pop("full_name", ""), **given}

    def save_extra(self, person) -> None:
        """Keep the details that only this event asks for."""
        values = custom_values(self.event, person)
        values |= {d.key: self.cleaned_data.get(f"f_{d.key}", "") for d in self.definitions if not d.builtin}
        PersonDetails.objects.update_or_create(event=self.event, person=person, defaults={"values": values})

    def find_or_add(self) -> Found:
        """The person these details belong to, or a new one. Someone already on the portal keeps the details they have:
        only blank ones are filled in. The details of this event alone are saved either way."""
        found = find_or_create(**self.who())
        if found.problem:
            raise ValidationError(f"{capfirst(found.problem)}.")
        self.save_extra(found.person)
        return found

    def save_to(self, person):
        values = custom_values(self.event, person)
        for d in self.definitions:
            name = f"f_{d.key}"
            if self.fields[name].disabled:
                continue
            value = self.cleaned_data.get(name, "")
            if d.builtin:
                attr = ATTR[d.applies_to][d.builtin]
                setattr(person, attr, (value or None) if attr == "email" else (value or ""))
            else:
                values[d.key] = value
        person.full_clean(exclude=["password", "kl_email"])
        person.save()
        PersonDetails.objects.update_or_create(event=self.event, person=person, defaults={"values": values})
        return person
