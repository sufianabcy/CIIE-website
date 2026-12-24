"""The rounds, the mark sheets and the marks came out of the hackathon app. Nothing that was there before is lost, and the history of
the marks goes on: the database is taken back to the version before, filled in the old way, and brought forward again."""

from datetime import timedelta

import pytest
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from judging.models import Assignment, Round, RubricSettings, Score
from tests.old_portal import OldPortal, old_portal


class JudgingAmongTheHackathons(OldPortal):
    def score(self, stars, max_marks):
        """What a judge gave a team for the one line of the mark sheet."""
        now = timezone.now()
        event = self.table("events.Event").create(
            title="Hack", slug="hack", kind=self.table("events.EventKind").get(slug="hackathon"),
            starts_at=now, ends_at=now + timedelta(hours=5), status="published")
        round_ = self.table("hackathon.Round").create(event=event, name="Final", position=1, opens_at=now)
        line = self.table("hackathon.Criterion").create(round=round_, label="Idea", max_marks=max_marks)
        judge = self.table("access.EventJob").create(event=event, person=self.person("Dr. Judge"), job="judge")
        sheet = self.table("hackathon.Assignment").create(round=round_, faculty=judge, team=self.table("teams.Team").create(event=event, name="Comets"))
        return self.table("hackathon.Score").create(assignment=sheet, criterion=line, rating=stars, marks=stars * max_marks / 5)

    def kinds_of_rows(self) -> dict[str, int]:
        return dict(self.table("contenttypes.ContentType").filter(app_label="hackathon").values_list("model", "pk"))


@pytest.fixture
def old(transactional_db):
    with old_portal(JudgingAmongTheHackathons, {"judging": None, "hackathon": "0026_teams_and_rooms_moved_out"}) as portal:
        yield portal


def test_marks_from_before_are_still_there_and_their_history_goes_on(old):
    before, kinds = old.score(stars=4, max_marks=10), old.kinds_of_rows()
    old.move()
    score = Score.objects.get(pk=before.pk)
    assert str(score.assignment) == "Final: Dr. Judge judges Comets" and str(score) == "Idea: 8.00"
    score.rating = 2
    score.save()
    assert list(score.events.order_by("pgh_id").values_list("pgh_label", "rating", "marks")) == [("insert", 4, 8), ("update", 2, 4)]
    # What the admin pages noted about a row, and who may change it, hang on the kind of row it is.
    ContentType.objects.clear_cache()
    for model in (Round, Assignment, Score):
        assert ContentType.objects.get_for_model(model).pk == kinds[model._meta.model_name]


def test_all_rounds_count_at_the_hackathons_from_before(old):
    """And at the other events, the last round decided who is filled in as the winner."""
    now = timezone.now()
    for kind in ("hackathon", "ideathon"):
        event = old.table("events.Event").create(title=kind, slug=kind, kind=old.table("events.EventKind").get(slug=kind),
                                                 starts_at=now, ends_at=now + timedelta(hours=5), status="published")
        old.table("hackathon.RubricSettings").create(event=event)
    old.move()
    assert dict(RubricSettings.objects.values_list("event__slug", "all_rounds_count")) == {"hackathon": True, "ideathon": False}
