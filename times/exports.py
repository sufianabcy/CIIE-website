"""The Excel file that says when each team is on."""

from teams.selectors import fetch_people

from .models import TeamTime
from .selectors import judges_in, rounds_with_times, times_in


def has_times(event) -> bool:
    return event.has("times") and TeamTime.objects.filter(team__event=event).exists()


def times_workbook(event, book) -> None:
    """One row for every turn, round by round, the first one first."""
    rows = []
    for round_ in rounds_with_times(event) or [None]:
        times, judges = list(times_in(event, round_)), judges_in(round_)
        fetch_people([time.team for time in times])
        for time in times:
            people = [member.registration.person.display_name for member in time.team.members.all()]
            rows.append([round_.name if round_ else "", time.starts_at, time.ends_at, time.where, time.team.number, time.team.name,
                         ", ".join(people), ", ".join(judge.person.display_name for judge in judges[time.team_id])])
    book.add("When each team is on", ["Round", "From", "Until", "Where", "Team no", "Team", "People", "Judges"], rows,
             text_columns=["Team no"], if_filled=["Round", "Where", "Team no", "Judges"])
