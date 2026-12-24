"""The database as an earlier version of the portal had it: taken back there, filled in the old way, and brought forward again."""

from contextlib import contextmanager

from django.apps import apps
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


class OldPortal:
    """The tables as they were, with short ways to fill them."""

    def __init__(self, before: dict):
        """`before`: the last migration of every module that changed since, or None for one that wasn't there yet. What needs a
        later one goes back with them."""
        executor = MigrationExecutor(connection)
        executor.migrate(list(before.items()))
        executor.loader.build_graph()
        self.apps = executor.loader.project_state([node for node in executor.loader.applied_migrations if node in executor.loader.graph.nodes]).apps
        self.people = 0

    def table(self, name):
        return self.apps.get_model(name).objects

    def person(self, name="", **kwargs):
        self.people += 1
        return self.table("people.Person").create(full_name=name or f"Person {self.people}", email=f"old{self.people}@example.com", **kwargs)

    def move(self):
        """What the next deploy does."""
        bring_forward()


class OldNames:
    """Today's tables, for a migration from when they were all in the hackathon app: old_names.get_model("hackathon", "Team")."""

    def get_model(self, app, name):
        homes = ("teams", "judging", "hackathon") if app == "hackathon" else (app,)
        return next(apps.get_model(home, name) for home in homes if name.lower() in apps.all_models[home])


old_names = OldNames()


def bring_forward():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@contextmanager
def old_portal(portal: type[OldPortal], before: dict, left_behind: list[str] | None = None):
    """`left_behind`: the old tables, which the portal of today doesn't know any more, so they are emptied here."""
    try:
        yield portal(before)
    finally:
        bring_forward()
        if left_behind:
            with connection.cursor() as cursor:
                cursor.execute(f"TRUNCATE {', '.join(left_behind)}")
