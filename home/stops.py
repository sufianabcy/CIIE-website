"""The stops of an event, from its page on the website to the report: where each one stands, and the button that opens it.

Which stops there are depends on the event's blocks (events/blocks.py), and which buttons on what someone may do there.
"""

from dataclasses import dataclass, field

from django.db.models import Count, Q
from django.urls import reverse
from django.utils.text import capfirst, get_text_list

from access.models import EventJob
from attendance.selectors import as_it_stands, days_without_a_list, lists_of, rounds_without_a_list, where_to_tick
from events.blocks import BLOCKS
from events.models import Event
from events.selectors import missing_in_report, places, report_numbers
from hackathon.models import Assignment
from hackathon.rubric import eligible_teams, eliminating, sheets_of
from registrations.answers import unanswered
from results.selectors import prizes
from teams.selectors import ideas_closed, last_moment, problems_are_out, rules_of
from times.selectors import round_to_plan, times_in, without_a_time

from .words import is_on, moment

Stage, Job = Event.Stage, EventJob.Job
ADMIN = "admin"  # instead of a right, for what only an admin does


@dataclass
class Stop:
    title: str
    icon: str
    says: str  # where it stands
    url: str = ""
    button: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)  # the other pages of this stop: [(words, address)]
    signup: str = ""  # "open" or "closed", where whoever runs the event can switch it
    missing: bool = False  # the event can't go well before something is done here
    now: bool = False  # the one to go to next


def stops_of(event, rights) -> list[Stop]:
    """In the order in which an event goes through them, with only what this person may open."""
    makers = [_page, _who_does_what, _people, _questions, _teams, _problems, _ideas, _rooms, _judging, _times, _who_came, _winners, _report]
    if event.status == Event.Status.CANCELLED:
        makers = [_page, _who_does_what, _people, _teams]
    stops = [stop for make in makers if (stop := make(event, rights))]
    if event.status == Event.Status.PUBLISHED:
        next_up = [stop for stop in stops if stop.now] or [stop for stop in stops if stop.missing]
        for stop in stops:
            stop.now = stop in next_up[:1]
    return stops


def coming_later(event) -> list[str]:
    """What this event has once the website can do it."""
    if event.status == Event.Status.CANCELLED:
        return []
    return [block.label for name, block in BLOCKS.items() if event.has(name) and not block.ready]


def _to(name, event, *args) -> str:
    return reverse(name, args=[event.slug, *args])


def _how_many(n, one, many="") -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


# --- Before the event -------------------------------------------------------------------------------


def _page(event, rights) -> Stop:
    says = {
        Stage.DRAFT: "A draft. It is not on the website yet.",
        Stage.WAITING: "It waits for an admin's yes. It is not on the website yet.",
        Stage.CANCELLED: "The website says that this event was cancelled.",
    }.get(event.stage, "For practice. Only the organisers can see it." if event.is_practice else "Everyone can see it on the website.")
    stop = Stop("The event's page", "calendar", says, event.get_absolute_url(), "See the page")
    if rights.can("edit_event"):
        stop.links = [("Name and text", _to("event_what", event)), ("When and where", _to("event_when", event)), ("Who can come", _to("event_who", event))]
    if rights.is_admin:
        stop.links.append(("What it has", _to("event_blocks", event)))
    return stop


def _who_does_what(event, rights) -> Stop:
    jobs = dict(event.jobs.active().values_list("job").annotate(n=Count("pk")))
    counted = [_how_many(jobs[job.value], job.label.lower()) for job in Job if job.value in jobs]
    return Stop("Who does what", "users", f"{get_text_list(counted, 'and')}." if counted else "Nobody helps yet.",
                _to("event_people", event), "See who helps")


def _people(event, rights) -> Stop:
    n, signs_up = places(event).count(), event.has("signup") and not event.is_walk_in and not event.is_over
    says = f"{_how_many(n, 'person has', 'people have')} a place." if n else "Nobody has a place yet."
    if event.is_walk_in:
        says = f"Nobody signs up. {_how_many(n, 'person is', 'people are')} on the list." if n else "Nobody signs up. Whoever comes goes on the list."
    elif signs_up and event.status == Event.Status.PUBLISHED:
        is_open, why = event.registration_state()
        says += " Sign-up is open." if is_open else f" {why}"
    stop = Stop("People", "ticket", says, _to("participants", event), "See the people")
    if signs_up and event.status != Event.Status.CANCELLED:
        stop.signup = "open" if event.registration_enabled else "closed"
    if event.has("excel") and rights.can("import"):
        stop.links.append(("Upload an Excel sheet", f"{_to('hackathon_import_start', event)}?kind=students"))
    if event.has("teams") and rights.can("email_people"):
        stop.links.append(("Email them how to sign in", _to("hackathon_invites", event)))
    return stop


def _questions(event, rights) -> Stop | None:
    if not event.has("questions") or not rights.can("edit_event"):
        return None
    questions, people = list(event.questions_asked()), places(event).only("event", "answers")
    change = _to("event_questions", event), "Change the questions"
    if not questions or not people:
        return Stop("Questions at sign-up", "question", f"{_how_many(len(questions), 'question')}." if questions else "No extra questions.", *change)
    says, missing = f"{_how_many(len(questions), 'question')}.", sum(bool(unanswered(place, questions)) for place in people)
    if missing:
        says += f" {_how_many(missing, 'person still has', 'people still have')} to answer."
    return Stop("Questions at sign-up", "question", says, _to("event_answers", event), "See the answers", links=[change[::-1]])


def _teams(event, rights) -> Stop | None:
    if not event.has("teams"):
        return None
    n, alone = event.teams.count(), places(event).filter(team_membership=None).count()
    says = f"{_how_many(n, 'team')}." if n else "No teams yet."
    if alone:
        says += f" {_how_many(alone, 'person is', 'people are')} not in a team."
    stop = Stop("Teams", "users", says, _to("event_teams", event), "See the teams")
    if event.has("excel") and rights.can("import"):
        stop.links.append(("Upload teams", f"{_to('hackathon_import_start', event)}?kind=teams"))
    return stop


def _problems(event, rights) -> Stop | None:
    if not event.has("problems"):
        return None
    n, teams = event.problems.count(), event.teams.count()
    if not n:
        return Stop("Problems", "lightbulb", "No problems yet. Each team picks one from your list.", _to("event_problems", event),
                    "Make the list" if rights.can("edit_teams") else "See the problems", missing=not event.is_over and not event.is_hackathon)
    says = f"{_how_many(n, 'problem')}."
    if not problems_are_out(event):
        says += f" Teams see them from {moment(rules_of(event).problems_from)}."
    elif teams:
        says += f" {event.teams.exclude(problem=None).count()} of {_how_many(teams, 'team')} have picked one."
    return Stop("Problems", "lightbulb", says, _to("event_problems", event), "See the problems")


def _ideas(event, rights) -> Stop | None:
    if not event.has("ideas"):
        return None
    title, one = ("Projects", "project") if event.is_hackathon else ("Ideas", "idea")
    teams, sent = event.teams.count(), event.teams.with_an_idea().count()
    says = f"{sent} of {_how_many(teams, 'team')} have sent in their {one}." if teams else f"Teams send in their {one} here."
    if event.is_hackathon and not rules_of(event).ideas_until:
        says = f"Teams can send in their {one} once you choose a last moment for it."
    elif not ideas_closed(event):
        says += f" They can until {moment(last_moment(event))}."
    return Stop(title, "note", says, _to("event_ideas", event), f"See the {title.lower()}")


def _rooms(event, rights) -> Stop | None:
    if not event.has("rooms"):
        return None
    n, without = event.rooms.count(), event.teams.filter(room=None).count()
    says = f"{_how_many(n, 'room')}." if n else "No rooms yet."
    if n and without:
        says += f" {_how_many(without, 'team has', 'teams have')} no room."
    return Stop("Rooms", "door", says, _to("event_rooms", event), "See the rooms", missing=not event.is_over and (not n or bool(without)))


# --- Judging ----------------------------------------------------------------------------------------


def _judging(event, rights) -> Stop | None:
    if not event.has("judges"):
        return None
    says, needs, page, button = _next_for_judging(event)
    stop = Stop("Judges and marks", "star-four", says, missing=bool(needs) and not event.is_over)
    if needs and all(rights.is_admin if right == ADMIN else rights.can(right) for right in needs):
        stop.url, stop.button = page, button
        stop.now = needs == [ADMIN]  # the teams wait to hear whether they go on
    elif needs:
        stop.says += " Ask an admin to do this."
        stop.url, stop.button = _look_at(needs[0], event)
    elif rights.can("see_marks") and Assignment.objects.filter(round__event=event, scores__isnull=False).exists():
        stop.url, stop.button = _to("hackathon_marks", event), "See the marks"
    else:
        stop.url, stop.button = _to("hackathon_manage_rounds", event), "See the rounds"
    stop.links = [("Judges", _judges(event)), ("Rounds", _to("hackathon_manage_rounds", event)),
                  ("Who marks which team", _to("hackathon_manage_allocations", event))]
    if rights.can("see_marks"):
        stop.links.append(("Marks", _to("hackathon_marks", event)))
    return stop


def _judges(event) -> str:
    """The list of judges: a page of their own at a hackathon, else a part of Who does what."""
    return _to("hackathon_manage_faculty", event) if event.is_hackathon else f"{_to('event_people', event)}#judges"


def _look_at(right, event) -> tuple[str, str]:
    """For someone without this right, which the next thing to do needs: the page where it shows, and its button."""
    return {
        "add_judges": (_judges(event), "See the judges"),
        "edit_rounds": (_to("hackathon_manage_rounds", event), "See the rounds"),
        "edit_allocations": (_to("hackathon_manage_allocations", event), "See who marks which team"),
        ADMIN: (_to("hackathon_manage_rounds", event), "See the rounds"),
    }[right]


def _next_for_judging(event) -> tuple[str, list[str], str, str]:
    """(where judging stands, the rights that the next thing to do needs, its page, its button). With nothing left to
    prepare there is only the first."""
    judges, rounds = event.jobs.judges().active().count(), list(event.rounds.prefetch_related("criteria"))
    if not judges:
        return "No judges yet.", ["add_judges"], _to("hackathon_manage_faculty_add" if event.is_hackathon else "event_people", event), "Add a judge"
    if not rounds:
        return "No round yet: what the judges look at, and when they give marks.", ["edit_rounds"], _to("hackathon_manage_round_add", event), "Add a round"
    for round_ in rounds:
        if not round_.criteria.all():
            return (f"{round_.name} has no mark sheet yet.", ["edit_rounds", "manage_fields"],
                    _to("hackathon_manage_round_edit", event, round_.pk), "Make the mark sheet")
    round_ = next((r for r in rounds if r.state == "open"), None) or next((r for r in rounds if r.state != "closed"), rounds[-1])
    before = rounds[rounds.index(round_) - 1] if round_ != rounds[0] and round_.state in ("upcoming", "not scheduled") else None
    if before and eliminating(event) and before.assignments.filter(submitted_at__isnull=False).exists() and not before.outcomes.exists():
        return f"{before.name} is over. Which teams go on to {round_.name}?", [ADMIN], _to("hackathon_advance", event, before.pk), "Choose who goes on"
    teams = eligible_teams(round_).annotate(judges=Count("assignments", filter=Q(assignments__round=round_)))
    given = sum(bool(team.judges) for team in teams)
    if given < len(teams) and round_.state != "closed":
        return (f"{round_.name}: {given} of {len(teams)} teams have a judge.", ["edit_allocations"],
                _to("hackathon_manage_allocations", event), "Give them judges")
    if round_.state == "not scheduled":
        return f"{round_.name} has no time yet.", ["edit_rounds"], _to("hackathon_manage_round_edit", event, round_.pk), "Choose the time"
    if round_.state == "upcoming":
        return f"{round_.name} opens {moment(round_.opens_at)}.", [], "", ""
    sheets = sheets_of(round_).aggregate(all=Count("pk"), done=Count("submitted_at"))
    return f"{round_.name} is {round_.state}. {sheets['done']} of {sheets['all']} mark sheets are in.", [], "", ""


def _times(event, rights) -> Stop | None:
    if not event.has("times"):
        return None
    stop, round_ = Stop("Times", "clock", "No times yet.", _to("event_times", event), "See the times"), round_to_plan(event)
    if event.has("judges") and round_ is None:
        stop.says = "No times yet. They come after the first round is made."
        return stop
    times, rest = list(times_in(event, round_)), without_a_time(event, round_)
    if times:
        stop.says = f"{f'{round_}: ' if round_ else ''}{_how_many(len(times), 'team')}, from {moment(times[0].starts_at)}."
        if rest:
            stop.says += f" {_how_many(len(rest), 'team has', 'teams have')} no time."
    elif rest and rights.can("edit_teams"):
        stop.url, stop.button = _to("event_times_give", event), "Give every team a time"
    stop.missing = bool(rest) and not event.is_over and not event.is_hackathon
    return stop


# --- On the day, and after --------------------------------------------------------------------------


def _who_came(event, rights) -> Stop | None:
    if not event.has("names"):
        return None
    stop = Stop("Who came", "clipboard", _how_many_came(event), now=is_on(event))
    if not event.has_name_lists:
        if rights.is_admin:
            stop.url, stop.button = _to("classroom_lists", event), "Attendance"
        elif rights.can("see_floors"):
            stop.url, stop.button = _to("hackathon_floors", event), "See the rooms"
        return stop
    if rights.can("take_attendance"):
        stop.url, stop.button = where_to_tick(event), "Type ID numbers" if event.is_walk_in else "Tick names"
    stop.links = [("Counts", _to("door_counts", event))] if event.has("pass") else []
    stop.links.append(("List to print", _to("who_came_print", event)))
    lists = lists_of(event)
    if rights.can_everywhere("take_attendance") and (len(lists) > 1 or days_without_a_list(event, lists) or rounds_without_a_list(event, lists)):
        stop.links.append(("Lists", _to("name_lists", event)))
    return stop


def _how_many_came(event) -> str:
    everyone, room_by_room = places(event), not event.has_name_lists
    if event.is_over or room_by_room:
        came = everyone.who_came().count()
        if event.is_walk_in:
            return f"{_how_many(came, 'person', 'people')} came."
        says = f"{came} of {everyone.count()} were here."
        return f"Attendance is taken room by room. {says}" if room_by_room else says
    name, here, total = as_it_stands(event)
    if event.is_walk_in:
        says = f"{_how_many(here, 'person', 'people')} came so far." if here else "nobody has come yet."
    else:
        says = f"{here} of {total} are here." if here else "nobody is ticked yet."
    return f"{name}: {says}" if name else capfirst(says)


def _winners(event, rights) -> Stop | None:
    if not event.has("winners") or not rights.can("edit_event"):
        return None
    chosen = prizes(event)
    if not chosen:
        return Stop("Winners", "trophy", "Nobody yet.", _to("event_winners_choose", event), "Choose the winners",
                    missing=event.is_over and event.has("judges"))
    is_shown = all(prize.is_shown for prize in chosen)
    says = f"{_how_many(len(chosen), 'prize')}, " + ("on the event's page." if is_shown else "not on the event's page yet. Someone else looks at them first.")
    return Stop("Winners", "trophy", says, _to("event_winners", event), "See the winners", missing=event.is_over and not is_shown)


def _report(event, rights) -> Stop | None:
    if not event.has("report") or not rights.can("edit_event"):
        return None
    missing = len(missing_in_report(event, report_numbers(event)))
    return Stop("Report", "certificate", f"{_how_many(missing, 'thing')} to fill in." if missing else "Everything is filled in.",
                _to("event_report", event), "Open the report", missing=event.is_over and missing > 0)
