"""Boxes that several forms ask for."""

from django import forms


class MomentInput(forms.DateTimeInput):
    """A day and a time, picked on the calendar of the phone or the laptop."""

    input_type = "datetime-local"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%Y-%m-%dT%H:%M")
