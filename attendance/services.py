"""Noting who came, and everything around it: the lists, the links of the classrooms, and what is put right afterwards.

Every word about whether someone is here goes through note(). So each person has one line on a list, whoever noted them first
keeps the credit, and what was said before is in the change history."""

import re
from datetime import timedelta

import pgtrigger
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.utils.text import capfirst, get_text_list

from access.models import EventJob
from access.services import give_job
from hackathon.services import set_volunteer_rooms
from people.finder import find_typed
from people.models import Person, is_kl_email, is_kl_id
from people.services import issue_temp_password
from registrations.models import Registration
from registrations.services import RegistrationError, add_person, cancel

from .models import AttendanceList, ChangeRequest, Presence
from .selectors import (
    day_of, days_without_a_list, in_room_now, list_now, lists_of, may_take, people_on, rounds_without_a_list, with_presence,
)

How, Kind, Status = Presence.How, ChangeRequest.Kind, ChangeRequest.Status
ON_ARRIVAL = "On arrival"  # the name of the first list, once there is another one
TAKER_SWITCHES = {"take_attendance": True, "judge_attendance": False, "see_progress": False, "see_floors": True}
MOST_IDS = 200  # that can be typed in at once


class AttendanceError(Exception):
    """Something about who came that can't be noted or changed, with the reason to show. box: the one it is about, on a page
    with boxes to fill in."""

    def __init__(self, reason, *, box=None):
        super().__init__(reason)
        self.box = box


# --- Noting who is here -----------------------------------------------------------------------------


@transaction.atomic
def note(on, registration, is_here, *, by, how=How.LIST, gate="", why="", at=None) -> tuple[Presence, bool]:
    """Say on a list whether someone is here. Returns what stands there about them now, and whether that is new: someone who
    was noted the same way before keeps that, with its name and its time. at: when it was seen, if that wasn't just now;
    whatever was said later than that stands."""
    if is_here and not registration.is_confirmed:
        raise AttendanceError(f"{registration.person.display_name} has no place at this event any more.")
    at = at or timezone.now()
    said = {"is_here": is_here, "how": how, "by": by, "at": at, "gate": gate[:30], "note": why[:200],
            "team": registration.team if on.room_id else None}
    presence, is_new = Presence.objects.select_for_update().get_or_create(list=on, registration=registration, defaults=said)
    if is_new or presence.is_here == is_here or presence.at > at:
        return presence, is_new
    for field, value in said.items():
        setattr(presence, field, value)
    presence.save()
    return presence, True


@transaction.atomic
def untick(on, registration, *, by, why="", at=None) -> None:
    """Take a tick away. Whoever has none stays without: on a list of names nobody is noted as absent. Someone who was on the
    list only because they came leaves it with their last tick: that was the wrong number."""
    if not on.presences.filter(registration=registration, is_here=True).exists():
        return
    note(on, registration, False, by=by, why=why, at=at)
    if registration.just_came and not registration.presences.filter(is_here=True).exists():
        cancel(registration, by=by)


def note_what_waited(on, ticks, *, by) -> tuple[list[tuple[Presence, bool]], list[str]]:
    """What waited on a phone until it had a connection: (the id of someone's place, or an ID number that was typed; here or
    not; how many seconds ago). The phone says how long ago, because its clock may be wrong. Returns the same as add_ids()."""
    now, came, refused = timezone.now(), [], []
    places = on.event.registrations.select_related("person").in_bulk([who for who, _, _ in ticks if isinstance(who, int)])
    for who, is_here, seconds_ago in ticks:
        at = now - timedelta(seconds=seconds_ago)
        if isinstance(who, str):
            added, why_not = add_ids(on, who, by=by, at=at)
            came += added
            refused += why_not
        elif who in places:
            try:
                if is_here:
                    note(on, places[who], True, by=by, at=at)
                else:
                    untick(on, places[who], by=by, at=at)
            except AttendanceError as why:
                refused.append(str(why))
    return came, refused


def tick_team(on, team, *, by) -> None:
    for registration in people_on(on).filter(team_membership__team=team):
        note(on, registration, True, by=by)


def add_someone(on, *, kl_id="", email="", name="", phone="", by, how=How.WALK_IN, gate="", at=None) -> tuple[Presence, bool]:
    """Someone came who isn't on the list: they get a place at the event and a tick. how: WALK_IN for someone who never signed
    up, MANUAL_ADD for someone who says they did. at: see note()."""
    event = on.event
    who = find_typed(kl_id or email)  # already on the website, a faculty member by their employee ID included
    if who is None:
        if kl_id and not is_kl_id(kl_id):
            raise AttendanceError("Nobody has this ID yet, and a KL ID has 8 to 12 digits. Enter their KL ID or an email address.",
                                  box="kl_id_or_email")
        id_is_enough = event.is_walk_in and kl_id
        if not name and not id_is_enough:
            raise AttendanceError("They are new here, so type their name too.", box="name")
        who = {"name": name, "student_id": kl_id, "email": email, "phone": phone, "id_first": True, "needs_name": not id_is_enough,
               "institution": "KL University" if kl_id or is_kl_email(email) else ""}
    source = Registration.Source.WALK_IN if how == How.WALK_IN else Registration.Source.MANUAL
    try:
        added = add_person(event, who, source=source, by=by)
    except RegistrationError as exc:
        raise AttendanceError(capfirst(str(exc)), box="kl_id_or_email") from None
    if not added.new_here and not event.has("pass"):
        how = How.LIST  # they were on the list of names all along
    return note(on, added.registration, True, by=by, how=how, gate=gate, at=at)


def add_ids(on, typed, *, by, at=None) -> tuple[list[tuple[Presence, bool]], list[str]]:
    """People who came, by their ID numbers with spaces, commas or new lines between them. Returns what stands on the list about
    each of them now, with whether that is new, and why the others couldn't be added."""
    came, refused, numbers = [], [], list(dict.fromkeys(re.findall(r"[^\s,;]+", typed)))
    if len(numbers) > MOST_IDS:
        return came, [f"These are {len(numbers)} numbers. Type at most {MOST_IDS} at once."]
    for number in numbers:
        try:
            came.append(add_someone(on, **{"email" if "@" in number else "kl_id": number}, by=by, at=at))
        except AttendanceError as why:
            refused.append(f"{number}: {why}")
    return came, refused


@transaction.atomic
def forget(registrations) -> None:
    """Delete everything that was noted about these people, for when they are taken out of an event for good."""
    ChangeRequest.objects.filter(registration__in=registrations).delete()
    with pgtrigger.ignore("attendance.Presence:presence_never_deleted"):
        Presence.objects.filter(registration__in=registrations).delete()


# --- The lists of a whole event ---------------------------------------------------------------------


def first_list(event) -> AttendanceList:
    """The one list that an event starts with. It has no name while it is the only one."""
    return AttendanceList.objects.get_or_create(event=event, name="", room=None)[0]


def list_to_tick(event) -> AttendanceList:
    return list_now(lists_of(event)) or first_list(event)


def _without_a_name(lists) -> AttendanceList | None:
    return next((one for one in lists if not one.name), None)


@transaction.atomic
def one_for_each_day(event, *, by) -> None:
    """A list for each day that has none. The first list of the event becomes that of the day of its first tick."""
    lists = lists_of(event)
    days, only = days_without_a_list(event, lists), _without_a_name(lists)
    if only and days:
        ticked = only.presences.filter(is_here=True).order_by("at").first()
        only.day = min(max(day_of(event, ticked.at), days[0]), days[-1]) if ticked else days[0]
        only.name = f"Day {only.day}"
        only.save()
        days.remove(only.day)
    for day in days:
        AttendanceList.objects.create(event=event, name=f"Day {day}", day=day, created_by=by)


@transaction.atomic
def one_for_each_round(event, *, by) -> None:
    """A list for each round that has none, with only the teams that go on to it. The first list of the event becomes that of
    the first round."""
    lists = lists_of(event)
    rounds, only = rounds_without_a_list(event, lists), _without_a_name(lists)
    if only and rounds:
        only.round = rounds.pop(0)
        only.name = only.round.name
        only.save()
    for round_ in rounds:
        AttendanceList.objects.create(event=event, name=round_.name, round=round_, created_by=by)


def _checked_name(event, name, besides=None) -> str:
    name = " ".join(name.split())
    if not name:
        raise AttendanceError("Give the list a name, for example After lunch.", box="name")
    if any(one.label.lower() == name.lower() for one in lists_of(event) if one != besides):
        raise AttendanceError(f"There is a list called {name} already.", box="name")
    return name


@transaction.atomic
def add_list(event, name, starts_at=None, *, by) -> AttendanceList:
    """One more list for the whole event. The first one gets a name too, to tell them apart."""
    if first := _without_a_name(lists_of(event) or [first_list(event)]):
        first.name, first.day = ON_ARRIVAL, 1
        first.save()
    return AttendanceList.objects.create(event=event, name=_checked_name(event, name), opens_at=starts_at, created_by=by)


def rename_list(on, name) -> None:
    on.name = _checked_name(on.event, name, besides=on)
    on.save(update_fields=["name"])


@transaction.atomic
def remove_list(on) -> None:
    """Take away a list that wasn't used. Ticks that were taken away again go with it."""
    if on.presences.filter(is_here=True).exists():
        raise AttendanceError(f"Somebody is ticked on {on.label}, so it stays.")
    with pgtrigger.ignore("attendance.Presence:presence_never_deleted"):
        on.delete()


# --- Classrooms -------------------------------------------------------------------------------------


@transaction.atomic
def make_links(event, rooms, name, opens_at, minutes, *, by) -> list[AttendanceList]:
    """A list for each of these classrooms, with a link that works for so many minutes."""
    return [AttendanceList.objects.create(event=event, room=room, name=name, opens_at=opens_at,
                                          closes_at=opens_at + timedelta(minutes=minutes), created_by=by) for room in rooms]


def end_link(on) -> None:
    """The link stops working now, so the list is final."""
    on.closes_at = timezone.now()
    on.opens_at = min(on.opens_at, on.closes_at - timedelta(seconds=1))
    on.save(update_fields=["closes_at", "opens_at"])


def _and_others(people) -> str:
    """Their names, or how many they are when that is shorter."""
    return get_text_list([person.person.display_name for person in people], "and") if len(people) < 4 else f"{len(people)} people"


@transaction.atomic
def take(on, *, by, shown, before, ticked) -> list[str]:
    """Save the page of a classroom's list, and say what became of it.

    Only what changed on the page is saved, so two people who take the same classroom don't undo each other. Whoever nobody
    had noted yet is absent now, unless they came into the classroom after the page was opened.
    shown: who was on the page; before: who had a tick when it was opened; ticked: who has one now. All three are sets of ids.
    """
    on = AttendanceList.objects.select_for_update(of=("self",)).select_related("event").get(pk=on.pk)
    if not on.is_open():
        raise AttendanceError("This link has expired, so the attendance is final. Ask an admin for any change."
                              if on.is_final() else "This link isn't open yet.")
    people = with_presence(on, people_on(on))
    new_here = [person for person in people if person.pk not in shown and person.presence is None]
    for person in people:
        is_ticked = person.pk in ticked
        if person.pk in shown and (person.presence is None or is_ticked != (person.pk in before)):
            person.presence, _ = note(on, person, is_ticked, by=by, how=How.LINK)
    here = sum(bool(person.presence and person.presence.is_here) for person in people)
    says = [f"Saved: {here} of {len(people)} present. You can change it until the link expires."]
    if new_here:
        says.append(f"New in this classroom since you opened the page, and not marked yet: {_and_others(new_here)}.")
    if gone := ticked - {person.pk for person in people}:
        says.append(f"{len(gone)} of the students you ticked {'is' if len(gone) == 1 else 'are'} not in this classroom any more, "
                    "so nothing was marked for them.")
    return says


def correct(on, registration, is_here, *, by) -> Presence:
    """An admin says whether someone was in a classroom, whenever they like: a latecomer once the list is final, else a
    correction."""
    in_the_room = in_room_now(on).filter(pk=registration.pk).exists()
    if not in_the_room and not on.presences.filter(registration=registration).exists():
        raise AttendanceError(f"{registration.person.display_name} isn't a student in {on.room.name}.")
    how = How.LATE if is_here and on.is_final() else How.CORRECTION
    return note(on, registration, is_here, by=by, how=how)[0]


@transaction.atomic
def ask_for_a_change(on, registration_id, kind, want_here, why, *, by) -> ChangeRequest:
    """Whoever takes attendance in a classroom asks an admin to put something right."""
    if not may_take(by, on):
        raise PermissionDenied
    registration = people_on(on).filter(pk=registration_id).select_related("person").first()
    if registration is None:
        raise AttendanceError("Choose a student from this classroom.")
    if kind not in Kind.values:
        raise AttendanceError("Choose what happened.")
    if on.requests.filter(registration=registration, status=Status.PENDING).exists():
        raise AttendanceError(f"There is already a request for {registration.person.display_name} waiting for an admin.")
    return ChangeRequest.objects.create(list=on, registration=registration, kind=kind, want_here=want_here,
                                        note=why.strip()[:500], requested_by=by)


@transaction.atomic
def decide(request, approve, answer="", *, by) -> None:
    """An admin's answer. A yes marks the student, except when only their details were wrong."""
    if request.status != Status.PENDING:
        raise AttendanceError("This request was already decided.")
    if approve and request.kind != Kind.DETAILS:
        correct(request.list, request.registration, request.want_here, by=by)
    request.status = Status.APPROVED if approve else Status.REJECTED
    request.decided_by, request.decided_at, request.decision_note = by, timezone.now(), answer.strip()[:500]
    request.save()


@transaction.atomic
def clear_room(room) -> None:
    """Before a classroom is deleted: its links that nobody used go with it."""
    if Presence.objects.filter(list__room=room).exists() or ChangeRequest.objects.filter(list__room=room).exists():
        raise AttendanceError(f"Attendance was taken in {room.name}, so the room stays. Its number can still be changed.")
    room.attendance_lists.all().delete()


@transaction.atomic
def make_takers(event, names, rooms, days, *, by) -> list[tuple[Person, str]]:
    """New accounts for people who take attendance: [(person, password)]. The password is shown once and never stored."""
    takers = []
    for name in names:
        person = Person(full_name=name, email=None, source=Person.Source.IMPORT, profile_completed_at=timezone.now())
        person.set_unusable_password()
        person.save()
        job, _ = give_job(event, person, EventJob.Job.VOLUNTEER, switches=TAKER_SWITCHES, by=by)
        set_volunteer_rooms(job, rooms)
        takers.append((person, issue_temp_password(person, timezone.now() + timedelta(days=days))))
    return takers
