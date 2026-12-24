"""The Excel file with everyone who has, or had, a place at an event."""

from events.exports import PERSON_HEADERS, id_label, person_columns
from events.models import Question

from .answers import answers_of


def registrations_workbook(event, book) -> None:
    questions, code = list(event.questions.all()), id_label(event)
    asked = {f"{question.label} [{question.key}]": question for question in questions}
    headings = [code, "Status", "Source", "Registered at", *PERSON_HEADERS, "Form version", *asked]
    rows = [[r.pass_code_display, r.get_status_display(), r.get_source_display(), r.created_at, *person_columns(r.person), r.form_version,
             *(answer.text for answer in answers_of(r, questions))] for r in event.registrations.select_related("person").order_by("created_at")]
    book.add("Registrations", headings, rows, text_columns=["Phone", "KL ID", code],
             links=[heading for heading, question in asked.items() if question.kind == Question.Kind.LINK])
