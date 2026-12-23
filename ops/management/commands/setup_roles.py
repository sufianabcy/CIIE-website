from django.core.management.base import BaseCommand

from ops.roles import ensure_roles


class Command(BaseCommand):
    help = "Create or refresh the Admin role and its permissions."

    def handle(self, *args, **options):
        ensure_roles()
        self.stdout.write("Roles are up to date.")
