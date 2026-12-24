"""What the Django admin has about events: each page lists only those of the events that this person may edit."""

from django.contrib import admin

from .selectors import events_where


class ReadOnlyAdmin(admin.ModelAdmin):
    """A page to look things up on. They are changed on the website's own pages."""

    event = "event"  # how a row leads to its event

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).filter(**{f"{self.event}__in": events_where(request.user, "edit_event")})
