"""Boxes that several forms ask for, each with its rule in one place."""

from django import forms
from django.core.exceptions import ValidationError


class NameField(forms.CharField):
    """Someone's full name, with single spaces."""

    widget = forms.TextInput(attrs={"autocomplete": "name"})

    def __init__(self, *, label="Your name", max_length=150, **kwargs):
        super().__init__(label=label, max_length=max_length, **kwargs)

    def clean(self, value):
        name = " ".join(super().clean(value).split())
        if len(name) == 1:
            raise ValidationError("Type your full name.")
        return name


class PhoneField(forms.CharField):
    """A phone number, kept the way it was typed."""

    widget = forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel"})

    def __init__(self, *, label="Phone number", max_length=20, **kwargs):
        super().__init__(label=label, max_length=max_length, **kwargs)

    def clean(self, value):
        phone = super().clean(value)
        if phone and not 10 <= sum(ch.isdigit() for ch in phone) <= 15:
            raise ValidationError("Type a phone number with 10 to 15 digits.")
        return phone
