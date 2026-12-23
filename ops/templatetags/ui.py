"""Helpers for the shared page parts in templates/ui/."""

from django import template

register = template.Library()


@register.filter
def add_class(field, css):
    """{{ field|add_class:"form-control" }}: the box of a form field with these classes, so that forms say nothing about looks."""
    return field.as_widget(attrs={"class": f"{field.field.widget.attrs.get('class', '')} {css}".strip()})
