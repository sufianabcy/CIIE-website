from django.contrib import admin

from access.admin import ReadOnlyAdmin

from .models import ScanLog


@admin.register(ScanLog)
class ScanLogAdmin(ReadOnlyAdmin):
    list_display = ["created_at", "event", "outcome", "raw_input", "gate", "scanned_by"]
    list_filter = [("event", admin.RelatedOnlyFieldListFilter), "outcome", "gate"]
    search_fields = ["raw_input"]
    list_select_related = ["event", "scanned_by"]
