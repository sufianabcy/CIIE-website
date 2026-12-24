"""The Admin group: who is in it may do everything. What anyone else may do comes from their jobs at events (access/)."""

from django.apps import apps as global_apps
from django.contrib.auth.management import create_permissions

ADMIN_APPS = [
    "people", "events", "registrations", "teams", "attendance", "checkin", "results", "judging", "hackathon", "times", "mailer", "ops", "pghistory",
    "account", "socialaccount", "auth",
]
# Rows that are never deleted, even by admins: they deactivate, cancel or undo instead. (checkin is the table from before
# attendance.Presence: its rights are still there.)
NEVER_DELETE = {"person", "registration", "presence", "checkin", "scanlog", "result", "event", "outboxemail", "backuprun", "sitesettings"}
# Jobs at events took the place of these groups. They still say who was in them, and allow nothing.
UNUSED = ["Coordinator", "Supervisor", "Volunteer", "Faculty"]


def ensure_roles(apps=global_apps, **kwargs) -> None:
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    for app_config in global_apps.get_app_configs():
        create_permissions(app_config, verbosity=0)
    admin, _ = Group.objects.get_or_create(name="Admin")
    admin.permissions.set(Permission.objects.filter(content_type__app_label__in=ADMIN_APPS).exclude(
        codename__in=[f"delete_{m}" for m in NEVER_DELETE]
    ))
    for group in Group.objects.filter(name__in=UNUSED):
        group.permissions.clear()


def on_post_migrate(sender, **kwargs):
    ensure_roles()
