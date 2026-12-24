"""Excel files with the details that a hackathon asks for: the teams, the judges and organisers, and logins."""

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from events.exports import PERSON_HEADERS, about_this_file, only_if_filled, person_columns
from registrations.answers import answers_of
from spreadsheets.writing import Book
from teams.exports import idea_headings, problem_of
from teams.models import Team, TeamMember, team_number_order
from teams.selectors import size_limits

from .fields import display, ensure_fields


def _custom(event, applies_to):
    defs = [d for d in ensure_fields(event, applies_to) if not d.builtin]
    values = {p.person_id: p.values for p in event.person_details.all()}
    return [d.label for d in defs], lambda person: [display(d, values.get(person.pk, {}).get(d.key)) for d in defs]


def teams_workbook(event, book):
    """One row per student with their team, project, room and mentor; then one row per team."""
    questions, (idea, about) = list(event.questions.all()), idea_headings(event)
    custom_headers, custom_values = _custom(event, "student")
    members = sorted(
        TeamMember.objects.filter(team__event=event).select_related("team__room", "team__mentor", "team__problem", "registration__person"),
        key=lambda m: (team_number_order(m.team), m.registration.person.full_name.lower()),
    )
    book.add(
        "Students",
        ["Team no", "Team", "Problem", idea, "Category", "Room", "Mentor", "Registration ID"] + PERSON_HEADERS + custom_headers
        + [question.label for question in questions],
        [
            [m.team.number, m.team.name, problem_of(m.team), m.team.project_title, m.team.category, m.team.room.name if m.team.room else "",
             m.team.mentor_display, m.registration.pass_code_display] + person_columns(m.registration.person)
            + custom_values(m.registration.person) + [answer.text for answer in answers_of(m.registration, questions)]
            for m in members
        ],
        text_columns=["Team no", "Phone", "KL ID", "Registration ID"], if_filled=only_if_filled(event),
    )
    teams = sorted(Team.objects.filter(event=event).select_related("problem", "room", "mentor").prefetch_related("members__registration__person"),
                   key=team_number_order)
    slots = max([size_limits(event)[1]] + [len(t.members.all()) for t in teams])
    headers = ["Team no", "Team", "Problem", idea, about, "Category", "Link", "Room", "Mentor", "Size"]
    for n in range(1, slots + 1):
        headers += [f"Member {n} name" + (" (leader)" if n == 1 else ""), f"Member {n} email", f"Member {n} KL ID"]
    rows = []
    for t in teams:
        row = [t.number, t.name, problem_of(t), t.project_title, t.project_description, t.category, t.link, t.room.name if t.room else "",
               t.mentor_display, len(t.members.all())]
        for m in sorted(t.members.all(), key=lambda m: (not m.is_leader, m.registration.person.display_name)):
            p = m.registration.person
            row += [p.display_name, p.email or "", p.student_id]
        rows.append(row)
    book.add("Teams", headers, rows, text_columns=["Team no"], links=["Link"], if_filled=only_if_filled(event))


def staff_sheet(event, book) -> None:
    """The judges and the organisers of an event, with the details that it asks its faculty for."""
    custom_headers, custom_values = _custom(event, "faculty")
    staff = [
        [f.person.display_name, f.person.email or "", f.person.employee_id, f.person.branch, "Faculty", f.assignments.count()]
        + custom_values(f.person)
        for f in event.jobs.judges().select_related("person").prefetch_related("assignments")
    ] + [
        [o.person.display_name, o.person.email or "", o.person.employee_id or o.person.student_id, o.person.branch,
         f"Organiser ({o.person.get_kind_display()})", ""]
        for o in event.jobs.organisers().select_related("person")
    ]
    book.add("Faculty and organisers", ["Name", "Email", "Employee or KL ID", "Department", "Role", "Teams to judge"] + custom_headers,
             staff, text_columns=["Employee or KL ID"])


def credentials_file(event, issued, user) -> tuple[str, bytes]:
    """issued: [(person, roles, password)]. The only place temporary passwords are ever shown."""
    book = Book()
    url = settings.SITE_URL + reverse("signin")
    book.add(
        "Logins",
        ["Name", "Role", "Email", "Login ID", "Temporary password", "Expires", "Sign in at", "Note"],
        [
            [p.display_name, roles, p.email or "", p.login_id, password, p.temp_password_expires_at, url,
             "Sign in with your email or login ID. You'll choose your own password straight away."]
            for p, roles, password in issued
        ],
        text_columns=["Login ID", "Temporary password"],
    )
    about_this_file(book, event, "Logins (keep private: these are passwords)", user)
    stamp = timezone.localtime().strftime("%Y-%m-%d-%H%M")
    return f"{event.slug}-logins-{stamp}.xlsx", book.content()
