"""The menu above every page of a hackathon."""

from django import template
from django.urls import reverse

from access.parts import RUN_EVENT
from access.rules import Rights

register = template.Library()

ADMINS = "admins"
PAGES = [  # (section, label, page, what someone must be allowed to do here to see it)
    ("", "Overview", "hackathon_dashboard", RUN_EVENT),
    ("students", "Students", "hackathon_manage_students", RUN_EVENT),
    ("teams", "Teams", "hackathon_manage_teams", RUN_EVENT),
    ("rooms", "Rooms", "hackathon_manage_rooms", RUN_EVENT),
    ("faculty", "Faculty", "hackathon_manage_faculty", RUN_EVENT),
    ("people", "Who does what", "event_people", RUN_EVENT),
    ("rounds", "Rounds and rubric", "hackathon_manage_rounds", RUN_EVENT),
    ("allocations", "Allocations", "hackathon_manage_allocations", RUN_EVENT),
    ("attendance", "Attendance", "hackathon_manage_attendance", ADMINS),
    ("fields", "Fields", "hackathon_manage_fields", RUN_EVENT),
    ("floors", "By floor", "hackathon_floors", "see_floors"),
    ("marks", "Marks", "hackathon_marks", "see_marks"),
]


@register.inclusion_tag("hackathon/_nav.html", takes_context=True)
def hackathon_nav(context, section=""):
    """Nothing at another kind of event: there, the event's own page leads to each of these pages (home/stops.py)."""
    event = context["event"]
    if not event.is_hackathon:
        return {}
    rights = Rights(context["request"].user, event)
    return {"links": [(label, reverse(page, args=[event.slug]), key == section) for key, label, page, action in PAGES
                      if rights.is_admin or (action != ADMINS and rights.can(action))]}
