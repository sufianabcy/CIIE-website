from django.apps import AppConfig
from django.db.models.signals import post_migrate


class EventsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "events"

    def ready(self):
        from .services import ensure_kinds

        post_migrate.connect(ensure_kinds, sender=self, dispatch_uid="events_ensure_kinds")
