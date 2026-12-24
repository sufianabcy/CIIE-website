"""Excel files about the judging: which judge marks which team, and all the marks."""

from collections import Counter
from decimal import Decimal

from django.utils.text import get_text_list

from events.exports import only_if_filled
from teams.exports import idea_headings, kl_ids, problem_of
from teams.models import team_number_order

from . import rubric
from .allocation import not_theirs_any_more, two_rooms
from .models import Assignment, MarkChange
from .rubric_file import band_rows
from .selectors import ranking


def _number(value):
    return float(value) if isinstance(value, Decimal) else value


def allocations_workbook(event, book) -> None:
    """One row for each team of each judge, and what looks wrong about that."""
    rows = (
        Assignment.objects.filter(round__event=event)
        .select_related("round", "faculty__person", "team__room")
        .order_by("round__position", "team__room__name", "faculty__person__full_name", "team__name")
    )
    book.add(
        "Allocations",
        ["Round", "Block", "Floor", "Room", "Faculty", "Faculty email", "Employee ID", "Team no", "Team", "Category", "How", "Status"],
        [
            [a.round.name, *([room.block, room.floor, room.name] if (room := a.team.room) else ["", "", ""]), a.faculty.person.display_name,
             a.faculty.person.email or "", a.faculty.person.employee_id, a.team.number, a.team.name, a.team.category, a.get_source_display(),
             "Submitted" if a.submitted_at else "Not submitted"]
            for a in rows
        ],
        text_columns=["Employee ID", "Team no"], if_filled=only_if_filled(event),
    )
    problems = two_rooms(event) + not_theirs_any_more(event)
    fine = [words for block, words in {"rooms": "every faculty member judges one room per round", "mentors": "no mentor judges their own team"}.items()
            if event.has(block)]
    book.add("Warnings", ["Check these"], [[p] for p in problems] or [[f"None: {get_text_list(fine, 'and')}." if fine else "None."]])


def _so_far(sheets) -> str:
    """The line above the marks while some of them are still to come."""
    handed_in = sum(sheet.is_submitted for sheet in sheets)
    return f"Marking in progress: {handed_in} of {len(sheets)} marksheets submitted" if handed_in < len(sheets) else ""


def marks_workbook(event, book) -> None:
    """The teams, the best first; then a sheet for each round with every mark sheet, what is on those, and who changed marks."""
    rounds = list(event.rounds.select_related("key_criterion").prefetch_related("criteria"))
    sheets = sorted(
        Assignment.objects.filter(round__event=event).select_related("round", "faculty__person", "team__room").prefetch_related("scores"),
        key=lambda a: (a.round.position, team_number_order(a.team), a.faculty.person.display_name.lower()),
    )
    _final(event, rounds, sheets, book)
    for round_ in rounds:
        _round(event, round_, [sheet for sheet in sheets if sheet.round_id == round_.pk], book)
    _rubric(event, rounds, book)
    _changes(event, book)


def _final(event, rounds, sheets, book) -> None:
    settings, all_count = rubric.settings_for(event), rubric.settings_for(event).all_rounds_count
    theirs = {team.pk: team for team in event.teams.select_related("problem", "room").prefetch_related("members__registration__person")}
    rows = []
    for row in ranking(event):
        team, mine = theirs[row.team.pk], [sheet for sheet in sheets if sheet.team_id == row.team.pk and sheet.is_submitted]
        people = sorted((member.registration.person for member in team.members.all()), key=lambda person: person.display_name)
        advice = Counter(sheet.recommendation for sheet in mine if sheet.round_id == rounds[-1].pk and sheet.recommendation)
        rows.append(
            [team.number, team.name, problem_of(team), team.project_title, team.category, ", ".join(person.display_name for person in people),
             kl_ids(people), team.room.name if team.room else ""]
            + [_number(row.percents.get(round_.pk)) for round_ in rounds] + ([_number(row.total)] if all_count else [])
            + [row.place or None, rubric.furthest_round(team, rounds), _number(_self_score_gap(rounds, row, settings.self_score_max)),
               advice.most_common(1)[0][0] if advice else "", sum(len(sheet.red_flags or []) for sheet in mine)]
        )
    book.add(
        "Final",
        ["Team no", "Team", "Problem", idea_headings(event)[0], "Category", "Members", "Members' KL IDs", "Room"]
        + [f"{f'Round {round_.position}' if event.is_hackathon else round_.name} (out of 100)" for round_ in rounds]
        + (["Weighted total (out of 100)"] if all_count else [])
        + ["Rank", "Furthest round reached", "Self-score gap (faculty % minus self-score %)", "Recommendation", "Red flags"],
        rows, text_columns=["Team no", "Members' KL IDs"], if_filled=only_if_filled(event), note=_so_far(sheets),
    )


def _self_score_gap(rounds, row, out_of) -> Decimal | None:
    """How far the marks of a team are from what it gave itself, in the last round where a judge wrote that down."""
    for round_ in reversed(rounds):
        own = row.scores[round_.pk]["self_scores"] if out_of and round_.pk in row.scores else []
        if own:
            return (row.percents[round_.pk] - sum(own, Decimal(0)) / len(own) * 100 / out_of).quantize(Decimal("0.01"))
    return None


def _round(event, round_, sheets, book) -> None:
    lines, prompts = list(round_.criteria.all()), rubric.prompts(round_)
    headings = ["Team no", "Team", "Room", "Evaluator", "Employee ID"]
    for line in lines:
        headings += [f"{line.label} (/{line.max_marks.normalize():f})", f"{line.label} stars", f"{line.label} band"]
    headings += ["Total", "Out of", "Band", *prompts, "Red flags", "Self-score", "Recommendation", "Recommends advancing anyway",
                 "Remarks", "Status", "Submitted at"]
    rows = []
    for sheet in sheets:
        scores = {score.criterion_id: score for score in sheet.scores.all()}
        total = sheet.total() if scores else None
        cells = [sheet.team.number, sheet.team.name, sheet.team.room.name if sheet.team.room else "", sheet.faculty.person.display_name,
                 sheet.faculty.person.employee_id]
        for line in lines:
            marks, stars = (scores[line.pk].marks, scores[line.pk].rating) if line.pk in scores else (None, None)
            cells += [_number(marks), stars, rubric.band_for(event, marks, line.max_marks)]
        cells += [_number(total), _number(round_.out_of), rubric.band_for(event, total, round_.out_of)]
        cells += [(sheet.comments or {}).get(prompt, "") for prompt in prompts]
        cells += [", ".join(sheet.red_flags or []), _number(sheet.self_score), sheet.recommendation, "Yes" if sheet.advance_anyway else "",
                  sheet.remarks, "Submitted" if sheet.submitted_at else ("Draft saved" if scores else "Not started"), sheet.submitted_at]
        rows.append(cells)
    book.add(f"R{round_.position} {round_.name}", headings, rows, text_columns=["Team no", "Employee ID"], if_filled=only_if_filled(event),
             note=_so_far(sheets))


def _to_go_on(round_) -> str:
    """What a team needs to go on from this round, in words."""
    needs = []
    if round_.min_total is not None:
        needs.append(f"at least {round_.min_total.normalize():f}")
    if round_.key_criterion_id and round_.key_min_band:
        needs.append(f"{round_.key_criterion.label} at least {round_.key_min_band}")
    text = " and ".join(needs)
    if round_.allow_override:
        text += ("; " if text else "") + "evaluators may recommend advancing anyway"
    return text


def _rubric(event, rounds, book) -> None:
    settings, rows = rubric.settings_for(event), []
    for round_ in rounds:
        rows.append([round_.name, "", "", _number(round_.total_marks), "", "",
                     _number(rubric.weight(round_)) if settings.all_rounds_count else None, round_.focus, _to_go_on(round_),
                     " / ".join(rubric.prompts(round_))])
        rows += [["", line.label, line.tag, _number(line.max_marks), line.strong_text, line.weak_text, None] for line in round_.criteria.all()]
    rows += [[], ["Bands", "From % of the maximum", "To %", "Meaning"]]
    rows += [[band["name"], band["min_percent"], band["max_percent"], band["meaning"]] for band in band_rows(event)]
    rows += [[], ["Student self-score out of", settings.self_score_max or "none"],
             ["Recommendations", "; ".join(settings.recommendations or [])], ["Red flags", "; ".join(settings.red_flags or [])]]
    if settings.guidance:
        rows.append(["Guidance for faculty", settings.guidance])
    book.add("Rubric", ["Round", "Criterion", "Tag", "Max marks", "Strong", "Weak", "Round weight", "Focus", "Advance rule",
                        "Comment prompts"], rows)


def _changes(event, book) -> None:
    changes = MarkChange.objects.filter(assignment__round__event=event).select_related(
        "assignment__round", "assignment__team", "assignment__faculty__person", "changed_by"
    ).order_by("changed_at")
    book.add(
        "Mark changes",
        ["Changed at", "Changed by", "What", "Round", "Team no", "Team", "Faculty", "Reason", "Before", "After"],
        [
            [c.changed_at, c.changed_by.display_name, c.get_kind_display(), c.assignment.round.name,
             c.assignment.team.number, c.assignment.team.name,
             c.assignment.faculty.person.display_name, c.reason,
             ", ".join(f"{k}: {v:g}" for k, v in c.before.items()), ", ".join(f"{k}: {v:g}" for k, v in c.after.items())]
            for c in changes
        ],
        text_columns=["Team no"],
    )
