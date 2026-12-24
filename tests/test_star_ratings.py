"""Faculty rate each criterion with 1 to 5 stars; marks = stars / 5 x the criterion's maximum, worked out on the server."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from hackathon.services import allocate_room
from judging import services
from judging.models import Criterion, Score, marks_for_rating
from tests.marking import typed_marks
from tests.test_hackathon import hack, setup  # noqa: F401


@pytest.mark.parametrize("max_marks, expected", [
    (10, [2, 4, 6, 8, 10]),
    (20, [4, 8, 12, 16, 20]),
    (50, [10, 20, 30, 40, 50]),
    (100, [20, 40, 60, 80, 100]),
    (15, [3, 6, 9, 12, 15]),
    (7, ["1.4", "2.8", "4.2", "5.6", "7"]),
    ("7.5", ["1.5", "3", "4.5", "6", "7.5"]),
    ("12.25", ["2.45", "4.9", "7.35", "9.8", "12.25"]),
    ("0.55", ["0.11", "0.22", "0.33", "0.44", "0.55"]),
    ("12.34", ["2.47", "4.94", "7.40", "9.87", "12.34"]),  # 2.468 -> 2.47, 9.872 -> 9.87: two decimals, halves up
])
def test_stars_convert_to_marks_using_the_criterion_maximum(max_marks, expected):
    assert [marks_for_rating(n, Decimal(str(max_marks))) for n in range(1, 6)] == [Decimal(str(e)) for e in expected]


def _alpha(setup):
    a = setup["faculty"][0]
    round1 = setup["rounds"][0]
    allocate_room(round1, a, setup["rooms"][0])
    idea, demo = round1.criteria.all()
    return a, a.assignments.get(round=round1, team__name="Alpha"), idea, demo


def test_stored_marks_always_come_from_the_stars(setup):
    _, assignment, idea, _ = _alpha(setup)
    score = Score.objects.create(assignment=assignment, criterion=idea, rating=4, marks=Decimal("99"))
    assert (score.rating, score.marks) == (4, Decimal("8"))  # the 99 is ignored
    score.rating = 2
    score.save()
    score.refresh_from_db()
    assert score.marks == Decimal("4")
    with pytest.raises(IntegrityError), transaction.atomic():
        Score.objects.filter(pk=score.pk).update(rating=6)  # the database refuses it too


def test_re_rating_recalculates_and_unrated_criteria_are_not_zero(setup):
    _, assignment, idea, demo = _alpha(setup)
    services.save_ratings(assignment, {idea: 3, demo: None}, "", False)
    assert list(assignment.scores.values_list("criterion__label", "rating", "marks")) == [("Idea", 3, Decimal("6"))]
    with pytest.raises(ValidationError, match="Rate every criterion before submitting: Demo"):
        services.save_ratings(assignment, {idea: 3, demo: None}, "", True)
    assignment.refresh_from_db()
    assert not assignment.is_submitted
    services.save_ratings(assignment, {idea: 5, demo: 2}, "", True)
    assert assignment.total() == Decimal("18")  # 10 + 8
    with pytest.raises(services.MarkingClosed):  # submitted: locked, as before
        services.save_ratings(assignment, {idea: 1, demo: 1}, "", False)
    with pytest.raises(ValidationError, match="another round"):
        services.change_marks(assignment, None, {setup["rounds"][1].criteria.get(): 3}, "fix")


def test_changing_a_maximum_recalculates_starred_marks_but_typed_marks_hold_it(setup):
    a, assignment, idea, demo = _alpha(setup)
    services.save_ratings(assignment, {idea: 4, demo: 4}, "", False)
    idea.max_marks = Decimal("15")
    idea.save()
    assert assignment.scores.get(criterion=idea).marks == Decimal("12")
    idea.max_marks = Decimal("5")
    idea.full_clean()  # starred marks follow the maximum, so lowering it is fine
    beta = a.assignments.get(round=idea.round, team__name="Beta")
    typed_marks(beta, {demo: 18})
    demo.max_marks = Decimal("10")
    with pytest.raises(ValidationError, match="already gave 18"):
        demo.full_clean()


def test_marksheet_shows_stars_marks_and_the_total_out_of_the_maximum(client, setup):
    a, assignment, idea, demo = _alpha(setup)
    round1 = idea.round
    for i, label in enumerate(("Technical", "Innovation"), start=3):
        Criterion.objects.create(round=round1, label=label, max_marks=10, position=i)
    Criterion.objects.filter(pk=demo.pk).update(max_marks=10)
    client.force_login(a.person)
    url = reverse("hackathon_mark", args=[assignment.pk])
    page = client.get(url).content.decode()
    assert page.count('class="star-input"') == 20 and 'class="star-rating" role="radiogroup"' in page
    assert "/ 40" in page  # the round is out of the criteria's maxima: 4 x 10
    criteria = list(round1.criteria.all())
    data = {f"c_{c.pk}": str(n) for c, n in zip(criteria, (4, 5, 3, 4))}
    client.post(url, {**data, "save": "1"})
    page = client.get(url).content.decode()
    assert '<span data-marks-total>32</span> / 40' in page  # 8 + 10 + 6 + 8
    assert '<strong data-star-marks>10</strong><span>/ 10</span>' in page
    client.post(url, {**data, f"c_{criteria[0].pk}": "1", "submit": "1"})
    assignment.refresh_from_db()
    assert assignment.is_submitted and assignment.total() == Decimal("26")


def test_old_typed_marks_still_count_and_can_be_replaced_by_stars(client, setup, admin_user):  # noqa: F811
    a, assignment, idea, demo = _alpha(setup)
    typed_marks(assignment, {idea: Decimal("7.5")})
    client.force_login(a.person)
    url = reverse("hackathon_mark", args=[assignment.pk])
    page = client.get(url).content.decode()
    assert "Given as marks before star ratings" in page and 'data-typed="7.5"' in page
    # Submitting with only Demo rated: Idea keeps its typed 7.5, and counts as given.
    client.post(url, {f"c_{demo.pk}": "3", "submit": "1"})
    assignment.refresh_from_db()
    assert assignment.is_submitted and assignment.total() == Decimal("19.5")
    assert assignment.scores.get(criterion=idea).rating is None
    # An admin re-rates Idea with stars on the change page; the reason and before/after are recorded.
    client.force_login(admin_user)
    change_url = reverse("hackathon_change_marks", args=[setup["event"].slug, assignment.pk])
    assert client.get(change_url).content.decode().count('class="star-input"') == 10
    client.post(change_url, {f"c_{idea.pk}": "4", "reason": "Re-rated", "action": "change"})
    assert (assignment.scores.get(criterion=idea).rating, assignment.scores.get(criterion=idea).marks) == (4, Decimal("8"))
    change = assignment.changes.get()
    assert (change.before["Idea"], change.after["Idea"]) == (7.5, 8.0)
    bad = client.post(change_url, {f"c_{idea.pk}": "9", "reason": "x", "action": "change"})
    assert "Choose from 1 to 5 stars." in bad.content.decode() and assignment.scores.get(criterion=idea).marks == 8
