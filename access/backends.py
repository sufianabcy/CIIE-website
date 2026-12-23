"""Lets organisers into the parts of the Django admin that belong to their events."""

from django.contrib.auth.backends import BaseBackend

from .selectors import events_where

# The admin's pages for an event: its details and questions, who registered, who came, and its results.
# Each of those pages lists only the events that this person may edit.
EVENT_PAGES = frozenset({
    "events.view_event", "events.change_event", "events.view_question", "events.add_question", "events.change_question",
    "registrations.view_registration", "checkin.view_checkin", "checkin.view_scanlog",
    "results.view_result", "results.add_result", "results.change_result",
})


class OrganiserBackend(BaseBackend):
    """Someone who may edit an event gets EVENT_PAGES for as long as they have that job. It never signs anyone in."""

    def get_user_permissions(self, user_obj, obj=None):
        if not user_obj.is_active or obj is not None:
            return frozenset()
        if not hasattr(user_obj, "_event_pages"):  # asked many times while one page is made
            user_obj._event_pages = EVENT_PAGES if events_where(user_obj, "edit_event").exists() else frozenset()
        return user_obj._event_pages

    def has_module_perms(self, user_obj, app_label):
        return any(name.startswith(f"{app_label}.") for name in self.get_user_permissions(user_obj))
