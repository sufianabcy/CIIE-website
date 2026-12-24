"""The Excel file with the winners."""

from events.exports import PERSON_HEADERS, name_of, person_columns


def results_workbook(event, book) -> None:
    in_teams, rows = event.has("teams"), []
    for r in event.results.select_related("registration__person", "registration__team_membership__team", "drafted_by", "checked_by"):
        team = [r.registration.team.name if r.registration.team else ""] if in_teams else []
        rows.append([r.rank, r.position, r.get_status_display(), *team, *person_columns(r.registration.person), r.note,
                     name_of(r.drafted_by), name_of(r.checked_by), r.published_at])
    book.add("Results", ["Rank", "Position", "Status", *["Team"] * in_teams, *PERSON_HEADERS, "Note", "Drafted by", "Checked by", "Published at"],
             rows, text_columns=["Phone", "KL ID"])
