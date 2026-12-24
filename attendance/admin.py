from django.contrib import admin

from access.admin import ReadOnlyAdmin

from .models import Presence
from .services import untick


@admin.register(Presence)
class PresenceAdmin(ReadOnlyAdmin):
    event = "list__event"
    list_display = ["at", "person", "event_name", "list_name", "is_here", "how", "gate", "by"]
    list_filter = [("list__event", admin.RelatedOnlyFieldListFilter), "is_here", "how", "gate"]
    search_fields = ["registration__person__full_name", "registration__person__student_id", "registration__pass_code"]
    list_select_related = ["registration__person", "list__event", "list__round", "list__room", "by"]
    actions = ["take_away"]

    @admin.display(description="Person")
    def person(self, presence):
        return presence.registration.person

    @admin.display(description="Event")
    def event_name(self, presence):
        return presence.list.event

    @admin.display(description="List")
    def list_name(self, presence):
        return str(presence.list)

    def has_change_permission(self, request, obj=None):
        return request.user.is_portal_admin and obj is None  # for the action below: a row itself can only be looked at

    @admin.action(description="Take away the ticks of the selected people")
    def take_away(self, request, queryset):
        ticked = list(queryset.filter(is_here=True))
        for presence in ticked:
            untick(presence.list, presence.registration, by=request.user, why="Taken away in the admin")
        self.message_user(request, f"{len(ticked)} tick{'' if len(ticked) == 1 else 's'} taken away. The change history still has them.")
