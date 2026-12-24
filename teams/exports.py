"""What the Excel files say about a team, whichever file it is."""


def idea_headings(event) -> tuple[str, str]:
    """Over the two columns with what a team wants to do."""
    return ("Project title", "Project description") if event.is_hackathon else ("Idea", "About the idea")


def problem_of(team) -> str:
    return team.problem.title if team.problem else ""


def kl_ids(people) -> str:
    """Their KL IDs, in the order of their names. Nothing when they are all from other colleges."""
    return ", ".join(person.student_id or "none" for person in people) if any(person.student_id for person in people) else ""
