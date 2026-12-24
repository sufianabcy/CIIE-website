"""The cards at the top of My events: one for each thing that someone's jobs at events ask of them."""

from dataclasses import dataclass

from django.urls import reverse
from django.utils import timezone

from access.models import EventJob
from access.rules import is_admin
from access.selectors import events_where
from attendance.selectors import as_it_stands, open_links, where_to_tick
from events.models import Event
from events.selectors import with_counts
from judging.selectors import JudgedRound, rounds_to_judge
from teams.selectors import teams_to_mentor
from times.selectors import by_time

from .words import is_on, moment

EVENTS_SHOWN = 3  # of the ones someone runs; the others are on Run events
CLASSROOMS_SHOWN = 3  # with an attendance link that works now; when there are more, one card opens the list of them
TEAMS_NAMED = 3  # when a mentor has more, the card only says how many
NO_TEAMS = "The organisers still have to give you teams."


@dataclass
class Card:
    """One thing to do at one event, with the button that opens it."""

    title: str
    event: Event
    icon: str
    url: str
    button: str
    state: str  # when it is, or until when it can be done
    note: str = ""  # which round, which rooms, how many signed up
    now: bool = False  # it waits for them right now
    over: bool = False  # only there to look back at
    done: int = 0
    total: int = 0
    counted: str = ""  # what done and total are, as in "3 of 8 teams marked"


def cards_for(person) -> list[Card]:
    """What waits for them now comes first, then the rest by the day of the event."""
    cards = _say_yes(person) + _run_events(person)
    jobs = person.jobs.current().exclude(event__status=Event.Status.CANCELLED).select_related("event").prefetch_related("rooms")
    for job in jobs:
        if job.job == EventJob.Job.JUDGE:
            cards += _give_marks(job)
        elif job.job == EventJob.Job.VOLUNTEER:
            cards += _look_after_rooms(job) if job.event.has("rooms") else _tick_names(job)
        elif job.job == EventJob.Job.MENTOR:
            cards += _mentor_teams(job)
    return sorted(cards, key=lambda card: (not card.now, card.event.starts_at))


# --- Judges -----------------------------------------------------------------------------------------


def _give_marks(job) -> list[Card]:
    event, rounds = job.event, rounds_to_judge(job)
    card = Card("Give marks", event, "star-four", reverse("hackathon_judge_event", args=[event.slug]), "See my teams", moment(event.starts_at))
    if not rounds:
        card.note = NO_TEAMS
        return [] if event.is_over else [card]
    shown = _round_to_show(rounds)
    card.note = " · ".join([shown.round.name, *shown.rooms, *_next_team(event, shown)])
    card.done, card.total, card.counted = shown.done, len(shown.assignments), "teams marked"
    if shown.round.state == "open":
        card.state = f"Open until {moment(shown.round.closes_at)}" if shown.round.closes_at else "Open now"
        if not shown.finished:
            card.now, card.button = True, "Give marks"
    elif shown.round.state == "upcoming":
        card.state = f"Opens {moment(shown.round.opens_at)}"
    else:
        card.state = "Closed" if shown.round.state == "closed" else "Not open yet"
        card.over = event.is_over
    return [card]


def _next_team(event, judged) -> list[str]:
    """When the next team of this judge is on, and which one it is, if the teams have times."""
    left = [sheet for sheet in by_time(event, judged.round, judged.assignments) if sheet.time and not sheet.submitted_at]
    return [f"{left[0].team.name} is on {moment(left[0].time.starts_at)}"] if left else []


def _round_to_show(rounds) -> JudgedRound:
    """An open round with teams left to mark, or another open one; else the next one to open; else the last."""
    opened = [r for r in rounds if r.round.state == "open"]
    ahead = [r for r in rounds if r.round.state in ("upcoming", "not scheduled")]
    return ([r for r in opened if not r.finished] or opened or ahead or rounds[-1:])[0]


# --- Volunteers -------------------------------------------------------------------------------------


def _look_after_rooms(job) -> list[Card]:
    event, today = job.event, reverse("hackathon_volunteer_today", args=[job.event.slug])
    rooms = ", ".join(room.name for room in job.rooms.all())
    card = Card("Look after my rooms", event, "door", today, "Open my rooms", moment(event.starts_at),
                note=rooms or "An organiser still has to give you rooms.", over=event.is_over)
    links = open_links(job.person, event)
    if len(links) > CLASSROOMS_SHOWN:
        return [Card("Take attendance", event, "clipboard", today, "Choose a classroom", "Open now", note=f"{len(links)} classrooms", now=True), card]
    return [*(_take_attendance(event, on) for on in links), card]


def _take_attendance(event, on) -> Card:
    return Card("Take attendance", event, "clipboard", on.get_absolute_url(), "Take attendance", f"Open until {moment(on.closes_at)}",
                note=f"{on.room.name} · {on.name}", now=True)


def _tick_names(job) -> list[Card]:
    if not job.allows("take_attendance"):
        return []
    event = job.event
    name, here, total = as_it_stands(event)
    card = Card("Tick names", event, "clipboard", where_to_tick(event), "Tick names", moment(event.starts_at),
                note=" · ".join(filter(None, [name, event.venue])), now=is_on(event), done=here, total=total, counted="are here")
    if event.is_walk_in:  # there is nobody to wait for, so there is no bar either
        card.title = card.button = "Type ID numbers"
        card.note, card.total = " · ".join(filter(None, [card.note, here and f"{here} came"])), 0
    return [card]


# --- Mentors ----------------------------------------------------------------------------------------


def _mentor_teams(job) -> list[Card]:
    event, teams = job.event, [team.name for team in teams_to_mentor(job)]
    if event.is_over and not teams:
        return []
    note = ", ".join(teams) if len(teams) <= TEAMS_NAMED else f"{len(teams)} teams"
    return [Card("Mentor my teams", event, "users", reverse("hackathon_mentor_event", args=[event.slug]), "Open my teams",
                 moment(event.starts_at), note=note or NO_TEAMS, over=event.is_over)]


# --- Organisers and admins --------------------------------------------------------------------------


def _say_yes(person) -> list[Card]:
    """For admins: the events that wait for a yes."""
    if not is_admin(person):
        return []
    return [Card("Say yes or no", event, "question", reverse("event_check", args=[event.slug]), "Look at it", moment(event.starts_at),
                 note=f"{event.asked_by.display_name if event.asked_by else 'An organiser'} asked {moment(event.asked_at)}", now=True)
            for event in Event.objects.waiting().select_related("asked_by")]


def _run_events(person) -> list[Card]:
    """The next events they run. An admin runs all of them, without having a job there."""
    ahead = events_where(person).filter(ends_at__gte=timezone.now()).exclude(status=Event.Status.CANCELLED).order_by("starts_at")
    if is_admin(person):
        ahead = ahead.filter(asked_at=None)  # the ones that wait have a card of their own
    return [Card("Run the event", event, "gear", reverse("event_home", args=[event.slug]), "Open", moment(event.starts_at),
                 note=f"{_not_out_yet(event)}{_who_is_on_the_list(event)}", now=is_on(event) or bool(event.sent_back_note))
            for event in with_counts(ahead)[:EVENTS_SHOWN]]


def _who_is_on_the_list(event) -> str:
    if event.is_walk_in:
        return f"{event.came} came" if event.came else "Open for students"
    return f"{event.registered} signed up"


def _not_out_yet(event) -> str:
    if not event.is_draft:
        return ""
    if event.asked_at:
        return "Waiting for an admin's yes · "
    return "An admin wants something changed first · " if event.sent_back_note else "Draft, not on the website yet · "
