"""Rubric rules: scoring bands, rubric locking, team scores, the advancement rule and which teams go on."""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from teams.models import Team

from .models import DEFAULT_BANDS, DEFAULT_PROMPTS, DEFAULT_RECOMMENDATIONS, Assignment, Round, RoundOutcome, RubricSettings, Score

DEFAULT_WEIGHTS = {1: Decimal("0.25"), 2: Decimal("0.35"), 3: Decimal("0.40")}


def settings_for(event) -> RubricSettings:
    """What goes for all the mark sheets of an event. A hackathon starts with more on them than the other kinds, and there all
    rounds count. At the others the last round decides, since only the best teams get to it."""
    if event.is_hackathon:
        start = {"recommendations": DEFAULT_RECOMMENDATIONS}
    else:
        start = {"self_score_max": None, "eliminate_teams": event.has("rounds"), "all_rounds_count": False}
    row, _ = RubricSettings.objects.get_or_create(event=event, defaults={"bands": DEFAULT_BANDS, **start})
    return row


def bands(event) -> list[dict]:
    """Highest first."""
    return sorted(settings_for(event).bands or DEFAULT_BANDS, key=lambda b: -Decimal(str(b["min"])))


def names_bands(event) -> bool:
    """Whether the judges see the name of a band next to their marks: always at a hackathon, elsewhere once an admin has
    chosen the bands."""
    return event.is_hackathon or settings_for(event).bands != DEFAULT_BANDS


def band_for(event, marks, out_of) -> str:
    """The band a mark falls in, e.g. 26 out of 30 (87%) is Strong."""
    if marks is None or not out_of:
        return ""
    percent = Decimal(str(marks)) * 100 / Decimal(str(out_of))
    for b in bands(event):
        if percent >= Decimal(str(b["min"])):
            return b["name"]
    return bands(event)[-1]["name"] if bands(event) else ""


def band_rank(event, name) -> int:
    """0 for the top band; larger is lower. Unknown names rank lowest."""
    names = [b["name"] for b in bands(event)]
    return names.index(name) if name in names else len(names)


def prompts(round_) -> list[str]:
    return round_.comment_prompts or (DEFAULT_PROMPTS if round_.event.is_hackathon else [])


def weight(round_) -> Decimal:
    """How much a round counts, out of 1: what was chosen for it, or else as much as the others."""
    if round_.weight is not None:
        return round_.weight
    rounds = list(Round.objects.filter(event=round_.event).values_list("position", flat=True))
    if round_.event.is_hackathon and len(rounds) == 3 and round_.position in DEFAULT_WEIGHTS:
        return DEFAULT_WEIGHTS[round_.position]
    return (Decimal(1) / len(rounds)).quantize(Decimal("0.01")) if rounds else Decimal(0)


def shares(rounds) -> dict[int, Decimal]:
    """{round id: how much it counts}, for all the rounds of an event. They are 1 together, also when the weights are not."""
    weights = {round_.pk: weight(round_) for round_ in rounds}
    together = sum(weights.values()) or 1
    return {pk: each / together for pk, each in weights.items()}


def weights_problem(event) -> str:
    total = sum((weight(r) for r in Round.objects.filter(event=event)), Decimal(0))
    return "" if abs(total - 1) < Decimal("0.005") else f"The round weights add up to {total.normalize():f}, not 1."


def criteria_total(round_) -> Decimal:
    return sum((c.max_marks for c in round_.criteria.all()), Decimal(0))


def set_total(round_) -> None:
    """Make the round out of what its criteria add up to."""
    round_.total_marks = criteria_total(round_) or round_.total_marks
    round_.save(update_fields=["total_marks"])


def total_problem(round_) -> str:
    total = criteria_total(round_)
    if round_.criteria.exists() and total != round_.total_marks:
        return f"The criteria add up to {total.normalize():f}, but {round_.name} is out of {round_.total_marks.normalize():f}."
    return ""


def is_locked(round_) -> bool:
    """Once any marks exist for the round, its rubric is locked (an admin can unlock it)."""
    return Score.objects.filter(criterion__round=round_).exists() and not round_.rubric_unlocked


# --- Scores -----------------------------------------------------------------------------------


def team_score(round_, team) -> dict | None:
    """Averages of the submitted marksheets for this team and round: total and per criterion. None if none submitted."""
    return average_of(round_, Assignment.objects.filter(round=round_, team=team).prefetch_related("scores"))


def average_of(round_, sheets) -> dict | None:
    """team_score for these mark sheets of one team, with their scores fetched already."""
    submitted = [sheet for sheet in sheets if sheet.submitted_at]
    if not submitted:
        return None
    per_criterion = {}
    for c in round_.criteria.all():
        given = [s.marks for a in submitted for s in a.scores.all() if s.criterion_id == c.pk]
        per_criterion[c.pk] = (sum(given, Decimal(0)) / len(given)).quantize(Decimal("0.01")) if given else None
    totals = [a.total() for a in submitted]
    return {
        "total": (sum(totals, Decimal(0)) / len(totals)).quantize(Decimal("0.01")),
        "criteria": per_criterion, "judges": len(submitted),
        "override": any(a.advance_anyway for a in submitted),
        "self_scores": [a.self_score for a in submitted if a.self_score is not None],
    }


def percent(round_, total) -> Decimal | None:
    """A round score out of 100, against the criteria's maximums (the round's stated total if it has no criteria)."""
    out_of = round_.out_of or round_.total_marks
    if total is None or not out_of:
        return None
    return (Decimal(total) * 100 / out_of).quantize(Decimal("0.01"))


def meets_rule(round_, score) -> tuple[bool, list[str]]:
    """Whether a team's round score meets the round's advancement rule, and why not."""
    if score is None:
        return False, ["no submitted marks"]
    why = []
    if round_.min_total is not None and score["total"] < round_.min_total:
        why.append(f"total {score['total'].normalize():f} is under {round_.min_total.normalize():f}")
    if round_.key_criterion_id and round_.key_min_band:
        key = round_.key_criterion
        got = band_for(round_.event, score["criteria"].get(key.pk), key.max_marks)
        if band_rank(round_.event, got) > band_rank(round_.event, round_.key_min_band):
            why.append(f"{key.label} is {got or 'not marked'}, needs at least {round_.key_min_band}")
    return not why, why


def previous_round(round_):
    return Round.objects.filter(event=round_.event, position__lt=round_.position).order_by("-position").first()


def next_round(round_):
    return Round.objects.filter(event=round_.event, position__gt=round_.position).order_by("position").first()


def eliminating(event) -> bool:
    """Whether teams are eliminated between rounds at this event (off: every team goes through every round)."""
    return settings_for(event).eliminate_teams


def eligible_team_ids(round_):
    """Teams that may take part in this round: all of them, unless teams are eliminated between rounds; then those
    advanced from the previous round once an admin has decided (all before)."""
    if round_ is None or not eliminating(round_.event):
        return None
    before = previous_round(round_)
    if before is None or not before.outcomes.exists():
        return None
    return set(before.outcomes.filter(advanced=True).values_list("team_id", flat=True))


def eligible_teams(round_):
    ids = eligible_team_ids(round_)
    teams = Team.objects.filter(event=round_.event)
    return teams if ids is None else teams.filter(pk__in=ids)


def sheets_of(round_):
    """The mark sheets of the teams in this round. A team that didn't go on to it may have judges here from before that was
    decided: those don't count."""
    ids = eligible_team_ids(round_)
    return round_.assignments.all() if ids is None else round_.assignments.filter(team__in=ids)


def furthest_round(team, rounds) -> str:
    if rounds and not eliminating(rounds[0].event):
        # Nobody is eliminated: the last round the team was allocated in (or the first round).
        judged = [r for r in rounds if Assignment.objects.filter(round=r, team=team).exists()]
        return (judged or rounds)[-1].name if judged else rounds[0].name
    reached = rounds[0].name if rounds else ""
    for r in rounds[1:]:
        ids = eligible_team_ids(r)
        if ids is None or team.pk in ids:
            reached = r.name
        else:
            break
    return reached


def outcome(round_, team):
    return RoundOutcome.objects.filter(round=round_, team=team).first()


@transaction.atomic
def decide(round_, teams, going_on, by) -> None:
    """Of these teams of a round, the ones in going_on go on to the next one, and the others stop here."""
    chosen = {team.pk for team in going_on}
    for team in teams:
        RoundOutcome.objects.update_or_create(
            round=round_, team=team, defaults={"advanced": team.pk in chosen, "decided_by": by, "decided_at": timezone.now()})


def copy_rubric(source_event, target_event):
    """Copy rounds (matched by order), their criteria and the rubric settings from another event."""
    from .models import Criterion

    made = 0
    for src in Round.objects.filter(event=source_event).prefetch_related("criteria"):
        dst, _ = Round.objects.get_or_create(event=target_event, position=src.position, defaults={"name": src.name})
        if is_locked(dst):
            continue
        for field in ("name", "focus", "suggested_questions", "total_marks", "weight", "min_total", "key_min_band",
                      "allow_override", "comment_prompts"):
            setattr(dst, field, getattr(src, field))
        dst.save()
        dst.criteria.all().delete()
        key = None
        for c in src.criteria.all():
            new = Criterion.objects.create(round=dst, label=c.label, tag=c.tag, max_marks=c.max_marks, position=c.position,
                                           description=c.description, strong_text=c.strong_text, weak_text=c.weak_text)
            if src.key_criterion_id == c.pk:
                key = new
        dst.key_criterion = key
        dst.save(update_fields=["key_criterion"])
        made += 1
    src_settings, dst_settings = settings_for(source_event), settings_for(target_event)
    same = ["bands", "red_flags", "self_score_max", "recommendations", "guidance", "eliminate_teams"]
    for field in same + ([] if target_event.is_hackathon else ["all_rounds_count"]):  # at a hackathon they always do
        setattr(dst_settings, field, getattr(src_settings, field))
    dst_settings.save()
    return made
