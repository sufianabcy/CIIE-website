"""Who is this person? The one place that looks people up.

Sign-in, registration, the door, the Excel imports and the add forms all ask here, so they all get the same answer.
When each of them looked in its own way, one could miss a student another had already added, and add them again.
"""

import re
from dataclasses import dataclass

from allauth.account.models import EmailAddress
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.db.models.lookups import Exact
from django.utils import timezone

from .models import Person, is_kl_email, is_kl_id, normalise_email, student_id_from_kl_email

# --- Cleaning what was typed or read from Excel ---------------------------------------------------


def clean_id(raw) -> str:
    """A KL ID, employee ID or login ID: trimmed, and a number cell such as "2300031234.0" becomes "2300031234"."""
    value = str(raw if raw is not None else "").strip()
    return value.split(".", 1)[0] if re.fullmatch(r"\d+\.0+", value) else value


def clean_phone(raw) -> str:
    """Digits only, or the text as it is when it has none."""
    value = str(raw or "").strip()
    return re.sub(r"\D", "", value) or value


def kl_email_for(student_id) -> str:
    """The university address of a KL ID, which its owner signs in with: 2300012345 -> 2300012345@kluniversity.in."""
    student_id = clean_id(student_id)
    return (normalise_email(settings.KL_STUDENT_EMAIL_FORMAT.format(id=student_id)) or "") if student_id else ""


def id_or_email(text) -> dict:
    """What was typed in one box for a KL ID or an email, as find() and find_or_create() take it. Nothing for an empty box."""
    text = clean_id("".join(str(text or "").split()))
    if not text:
        return {}
    if "@" in text:
        try:
            validate_email(text)
        except ValidationError:
            raise ValidationError(f"{text} isn't a whole email address.") from None
        return {"student_id": student_id_from_kl_email(text), "email": normalise_email(text)}
    if not is_kl_id(text):
        raise ValidationError(f"{text} isn't a KL ID. That is a number of 8 to 12 digits, such as 2300012345.")
    return {"student_id": text, "email": ""}


# --- Looking someone up ---------------------------------------------------------------------------


def _same(field, value) -> Q:
    """This field has this value, ignoring case, asked the way the unique indexes are built: an import asks it for every
    row, and must not read the whole list of people each time."""
    if field == "student_id" and value.isdigit():
        return Q(student_id=value)
    return Q(Exact(Lower(field), value.lower()))


def _with_id(field, value) -> Person | None:
    return Person.objects.filter(_same(field, value)).first() if value else None


def owners_of(email) -> list[Person]:
    """Everyone this address belongs to, normally one person: they sign in with it, it is their KL email or the KL
    address of their KL ID, or they proved it with a code. The one who signs in with it comes first."""
    email = normalise_email(email)
    if not email:
        return []
    proved = list(EmailAddress.objects.filter(email=email, verified=True).values_list("user", flat=True))
    theirs = _same("email", email) | _same("kl_email", email) | Q(pk__in=proved)
    if student_id := student_id_from_kl_email(email):
        theirs |= _same("student_id", student_id)
    return sorted(Person.objects.filter(theirs), key=lambda p: (p.email != email, p.kl_email != email, p.pk))


def owner_of(email) -> Person | None:
    return next(iter(owners_of(email)), None)


def listed_with(email) -> list[Person]:
    """People this address is only written down for, with no proof that it is theirs: an organiser typed it, such as the
    Gmail column of a sheet, or a code was asked for and never used."""
    email = normalise_email(email)
    if not email:
        return []
    unproved = list(EmailAddress.objects.filter(email=email, verified=False).values_list("user", flat=True))
    people = Person.objects.filter(Q(contact_email=email) | Q(pk__in=unproved)).order_by("pk")
    if student_id := student_id_from_kl_email(email):
        people = people.filter(student_id__in=("", student_id))  # a KL address is its own KL ID's, whatever a sheet says
    return list(people)


@dataclass(frozen=True)
class Match:
    """The person some details belong to, nobody, or a problem to show: the details belong to different people."""

    person: Person | None = None
    problem: str = ""  # for organisers: it names the people
    public_problem: str = ""  # the same without names, for students and the door


def _name(person) -> str:
    """Their name and sign-in email, to tell two people with the same name apart."""
    return f"{person.display_name} ({person.email})" if person.full_name and person.email else person.display_name


def find(*, student_id="", employee_id="", login_id="", email="", id_first=False) -> Match:
    """Who these details belong to. When they point to different people that is a problem to sort out, never a guess.

    id_first (student lists and the door): the KL ID is the key. Whoever has it is the one, whatever the email says.
    """
    student_id, employee_id, login_id = clean_id(student_id), clean_id(employee_id), clean_id(login_id)
    email = normalise_email(email) or ""
    found = []  # (what was given, whose it is)
    if student_id:
        found += [("KL ID", _with_id("student_id", student_id)), ("KL email", owner_of(kl_email_for(student_id)))]
        student = next((person for _, person in found if person), None)
        if id_first and student:
            return Match(student)
    found += [("employee ID", _with_id("employee_id", employee_id)), ("login ID", _with_id("login_id", login_id))]
    known_by_id = any(person for _, person in found)
    if email:
        owner = owner_of(email)
        listed = [] if owner else listed_with(email)
        if len(listed) > 1 and not (student_id or employee_id or login_id):
            return Match(problem=f"the email {email} is on the list for {' and '.join(map(_name, listed))}, so an ID is needed too",
                         public_problem="more than one person has this email, so an ID is needed too")
        found.append(("email", owner or (listed[0] if len(listed) == 1 else None)))
    people = {}
    for what, person in found:
        if person:
            people.setdefault(person.pk, (what, person))
    if len(people) > 1:
        whose = ", ".join(f"the {what} to {_name(person)}" for what, person in people.values())
        return Match(problem=f"these details belong to different people: {whose}",
                     public_problem="these details belong to different people")
    if not people:
        return Match()
    [(_, person)] = people.values()
    if not known_by_id:  # known by the email alone, so an ID that disagrees with theirs means one of the two is wrong
        for given, theirs, label in ((student_id, person.student_id, "KL ID"), (employee_id, person.employee_id, "employee ID")):
            if given and theirs and given.lower() != theirs.lower():
                return Match(problem=f"the email {email} belongs to {person.display_name}, whose {label} is {theirs}",
                             public_problem=f"this email belongs to someone with a different {label}")
    return Match(person)


def find_typed(text) -> Person | None:
    """One box that takes whatever a person knows about themselves: an email, KL ID, employee ID or login ID."""
    text = clean_id(text)
    if "@" in text:
        return find(email=text).person
    return find(student_id=text, employee_id=text, login_id=text).person


def search(text, limit=20) -> list[Person]:
    """The organisers' search box: an exact ID or email first, then names, and IDs that start that way."""
    text = clean_id(" ".join(str(text or "").split()))
    if not text:
        return []
    if "@" in text:
        people = owners_of(text) + listed_with(text)
    else:
        people = list(Person.objects.filter(_same("student_id", text) | _same("employee_id", text) | _same("login_id", text)))
    if len(text) >= 3:
        like = Q(full_name__icontains=text) | Q(student_id__istartswith=text) | Q(employee_id__istartswith=text)
        people += Person.objects.filter(like, is_active=True).order_by("full_name")[:limit]
    return list({p.pk: p for p in people if p.is_active}.values())[:limit]


def taken_by(field, value, besides=None) -> Person | None:
    """Someone else who already has this email, KL ID or employee ID: each belongs to one person only."""
    if field in ("email", "kl_email"):
        people = owners_of(value)
    else:
        value = clean_id(value)
        people = Person.objects.filter(_same(field, value)) if value else []
    return next((p for p in people if besides is None or p.pk != besides.pk), None)


# --- Adding someone, once -------------------------------------------------------------------------


@dataclass(frozen=True)
class Found:
    """What find_or_create did: the person and whether they are new, or the problem that stopped it."""

    person: Person | None = None
    created: bool = False
    problem: str = ""
    public_problem: str = ""  # see Match


def _stopped(problem, public_problem="") -> Found:
    return Found(problem=problem, public_problem=public_problem or problem)


def _new_person(student_id, employee_id, email, source) -> Person:
    """A student signs in with the KL email of their KL ID, and any other address is kept as a contact address.
    An employee ID makes a faculty member."""
    kl_email = kl_email_for(student_id) if not employee_id else ""
    person = Person(source=source, kind=Person.Kind.FACULTY if employee_id else Person.Kind.STUDENT)
    if kl_email:
        person.email = person.kl_email = kl_email
        person.contact_email = email if email != kl_email else ""
    else:
        person.email = email or None
        person.kl_email = email if is_kl_email(email) else None
    if source != Person.Source.WALK_IN:
        person.profile_completed_at = timezone.now()  # a walk-in gives the rest when they register for an event themselves
    person.set_unusable_password()
    return person


def find_or_create(*, name="", student_id="", employee_id="", email="", phone="", source=Person.Source.IMPORT,
                   id_first=False, fill=True, needs_name=True, **details) -> Found:
    """The person these details belong to, or a new one. Nothing that someone already has is ever changed.

    fill: add what is missing to someone already here. Only for what organisers enter, never for what one student
    types about another. needs_name: False where an ID is enough for now, because they say their name when they sign in.
    details: anything else about them, such as branch and designation.
    """
    student_id, employee_id, email = clean_id(student_id), clean_id(employee_id), normalise_email(email) or ""
    if not (student_id or employee_id or email):
        return _stopped("needs an email, KL ID or employee ID")
    who = {"student_id": student_id, "employee_id": employee_id, "email": email, "id_first": id_first}
    match = find(**who)
    if match.problem:
        return _stopped(match.problem, match.public_problem)
    person, created = match.person, match.person is None
    if person and not fill:
        return Found(person)
    if created and not employee_id:
        student_id = student_id or student_id_from_kl_email(email)  # a student's KL address is their KL ID
    values = {"full_name": " ".join(str(name or "").split()), "student_id": student_id, "employee_id": employee_id,
              "phone": clean_phone(phone), **details}
    if created and needs_name and not values["full_name"]:
        return _stopped("no name")
    if person and taken_by("email", email, besides=person):
        email = ""  # it is somebody else's address: the KL ID says who this is, so don't give them that one
    if created:
        person = _new_person(student_id, employee_id, email, source)
    elif email and not person.email:
        person.email = email
    elif email and email not in (person.email, person.kl_email) and not person.contact_email:
        person.contact_email = email
    for field, value in values.items():
        if value and not getattr(person, field):
            setattr(person, field, value)
    try:
        person.full_clean(exclude=["password", "kl_email"])
        with transaction.atomic():
            person.save()
    except (ValidationError, IntegrityError) as exc:
        added_meanwhile = find(**who).person if created else None
        if added_meanwhile:
            return Found(added_meanwhile)
        if isinstance(exc, IntegrityError):
            return _stopped("someone else already uses this email, KL ID or employee ID")
        return _stopped("; ".join(message for messages in exc.message_dict.values() for message in messages))
    return Found(person, created)
