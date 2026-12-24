"""Boxes that several forms ask for."""

from django import forms
from django.utils.html import format_html


def with_a_line(name, line):
    """Something to pick, with a line under it that says what it is."""
    return format_html("<strong>{}</strong><small>{}</small>", name, line)


class MomentInput(forms.DateTimeInput):
    """A day and a time, picked on the calendar of the phone or the laptop."""

    input_type = "datetime-local"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%Y-%m-%dT%H:%M")
