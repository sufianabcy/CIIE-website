"""What people answer to the questions at sign-up: reading an answer from an Excel sheet, showing one person's, and adding up
everybody's."""

import re
from collections import Counter
from dataclasses import dataclass, field

from events.models import Question

Kind = Question.Kind
YES, NO = {"yes", "y", "true", "1"}, {"no", "n", "false", "0"}
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
COUNTED_NUMBERS = 8  # up to this many different numbers, a page says how many people gave each one


@dataclass(frozen=True)
class Answer:
    """One person's answer to one question, as it is saved: a text, "yes" or "no", a number, or a list where several can be
    picked. Nothing when they gave none."""

    question: Question
    value: object = ""

    @property
    def text(self) -> str:
        if isinstance(self.value, list):
            return ", ".join(map(str, self.value))
        text = str(self.value or "")
        return {"yes": "Yes", "no": "No"}.get(text.lower(), text) if self.question.kind == Kind.YES_NO else text

    @property
    def link(self) -> str:
        """Its address, when a link was asked for and this is one that a page may open."""
        return self.text if self.question.kind == Kind.LINK and re.match(r"https?://", self.text, re.I) else ""


def answers_of(registration, questions) -> list[Answer]:
    return [Answer(question, registration.answers.get(question.key, "")) for question in questions]


def unanswered(registration, questions) -> list[Question]:
    """The questions that everyone has to answer and this person hasn't, because someone else added them."""
    return [question for question in questions if question.required and not registration.answers.get(question.key)]


def read_answer(question, cell) -> tuple[object, str]:
    """(the answer in a cell of a sheet as the website saves it, or nothing with why it can't be one)."""
    cell = str(cell or "").strip()
    if not cell:
        return "", ""
    if question.kind == Kind.YES_NO:
        word = cell.lower()
        return ("yes", "") if word in YES else ("no", "") if word in NO else ("", "it is a question for yes or no")
    if question.kind == Kind.NUMBER:
        return (cell, "") if NUMBER.fullmatch(cell) else ("", "it asks for a number")
    if question.kind in Question.CHOICE_KINDS:
        options = {str(option).strip().lower(): option for option in question.options}
        if question.kind == Kind.CHOICE or cell.lower() in options:
            picked = [options.get(cell.lower())]
        else:
            picked = [options.get(part.strip().lower()) for part in re.split(r"[,;\n]", cell) if part.strip()]
        if None in picked:
            return "", f"the answers are {', '.join(map(str, question.options))}"
        return (picked if question.kind == Kind.MULTI_CHOICE else picked[0]), ""
    return cell, ""


# --- Everybody's answers ------------------------------------------------------------------------


@dataclass
class Tally:
    """What everyone answered to one question."""

    question: Question
    given: list[tuple] = field(default_factory=list)  # [(their place at the event, their answer)]
    asked: int = 0  # how many people have a place

    @property
    def counts(self) -> list[tuple[str, int, int]]:
        """[(an answer, how many people gave it, that in percent of those who answered)], for a question that has a few answers
        to pick from; nothing for one where everybody writes their own."""
        kind = self.question.kind
        said = Counter(text for _, answer in self.given
                       for text in (map(str, answer.value) if isinstance(answer.value, list) else [answer.text]))
        if kind in Question.CHOICE_KINDS:
            names = [str(option) for option in self.question.options]
            names += [text for text in said if text not in names]  # an option that was taken off again
        elif kind == Kind.YES_NO:
            names = ["Yes", "No"]
        elif kind == Kind.NUMBER and 0 < len(said) <= COUNTED_NUMBERS:
            names = sorted(said, key=lambda text: float(text) if NUMBER.fullmatch(text) else float("inf"))
        else:
            return []
        return [(name, said[name], round(100 * said[name] / len(self.given)) if self.given else 0) for name in names]


def tallies(event, questions) -> list[Tally]:
    """Everybody's answers, question by question."""
    places = list(event.registrations.filter(status="confirmed").select_related("person").order_by("person__full_name"))
    out = []
    for question in questions:
        answers = [(place, Answer(question, place.answers.get(question.key, ""))) for place in places]
        out.append(Tally(question, [(place, answer) for place, answer in answers if answer.text], len(places)))
    return out
