"""The pages that make an event, change it, and put it on the website.

A new event is made in four short pages: what, when, who, and a last look. The same pages change it later. The other pages
here are about its questions at sign-up and what the report says, and for admins about its blocks and the kinds of event.
"""

from contextlib import contextmanager
from copy import copy

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.crypto import get_random_string
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from access.decorators import admins_only
from access.rules import is_admin, may_start_events
from access.selectors import event_for
from teams.forms import TeamSizeForm
from teams.selectors import rules_of
from teams.services import set_rules

from . import services
from .blocks import BLOCKS
from .forms import BlocksForm, CancelForm, KindForm, QuestionForm, ReportForm, SendBackForm, WhatForm, WhenForm, WhoForm
from .models import Event, EventKind, Question
from .selectors import answers_of, places

# The pages with one question each: (form, heading, which page of a new event it is, the page before it)
QUESTIONS = {
    "what": (WhatForm, "What is it?", 1, "event_home"),
    "when": (WhenForm, "When and where?", 2, "event_what"),
    "who": (WhoForm, "Who can come?", 3, "event_when"),
}


@contextmanager
def _told(request, done: str):
    """The next page says that it is done, or why it can't be."""
    try:
        yield
    except services.NotAllowed as why:
        messages.error(request, str(why))
    else:
        messages.success(request, done)


# --- A new event ------------------------------------------------------------------------------------


def _first_page(request, form):
    """Page 1. Its answers go to page 2 in the address, and nothing is saved yet. The key tells page 2 that these are the
    same answers again, when someone comes back to it with the Back button of their phone."""
    return render(request, "events/ask.html", {
        "form": form, "heading": "What is it?", "step": 1, "back_url": reverse("manage"), "back_name": "Run events",
        "next_url": reverse("event_new_when"), "key": request.GET.get("key") or get_random_string(8), "button": "Next",
    })


@never_cache
@login_required
def new(request):
    if not may_start_events(request.user):
        raise PermissionDenied
    return _first_page(request, WhatForm(initial=request.GET.dict()))


@never_cache
@login_required
def new_when(request):
    """Page 2. With its answers the event is there, as a draft that only its organisers can see."""
    if not may_start_events(request.user):
        raise PermissionDenied
    key, made = request.session.get("event_made", ("", None))
    if key and key == request.GET.get("key") and (event := Event.objects.filter(pk=made).first()):
        return redirect("event_when", event.slug)
    what = WhatForm(request.GET)
    if not what.is_valid():
        return _first_page(request, what)
    form = WhenForm(request.POST or None, instance=Event(kind=what.cleaned_data["kind"]))
    if request.method == "POST" and form.is_valid():
        event = services.make_event(request.user, **what.cleaned_data, **form.cleaned_data)
        request.session["event_made"] = (request.GET.get("key"), event.pk)
        return redirect("event_who", event.slug)
    return render(request, "events/ask.html", {
        "form": form, "heading": "When and where?", "title": what.cleaned_data["title"], "step": 2,
        "back_url": f"{reverse('event_new')}?{request.GET.urlencode()}", "back_name": "What is it?", "button": "Next",
    })


# --- Each page again, to change its answers -----------------------------------------------------------


def _question(request, slug, page):
    event = event_for(request.user, slug, "edit_event")
    form_class, heading, step, before = QUESTIONS[page]
    form = form_class(request.POST or None, instance=copy(event))
    sizes = TeamSizeForm(request.POST or None, instance=rules_of(event)) if page == "who" and event.has("teams") else None
    if request.method == "POST" and all([form.is_valid(), sizes is None or sizes.is_valid()]):
        event = services.change(event, **form.cleaned_data)
        if sizes:
            set_rules(event, **sizes.cleaned_data)
        if event.is_draft:
            return redirect("event_check", event.slug)
        messages.success(request, "Saved.")
        return redirect("event_home", event.slug)
    return render(request, "events/ask.html", {
        "form": form, "more": sizes, "heading": heading, "title": event.title, "step": step if event.is_draft else 0,
        "back_url": reverse(before if event.is_draft else "event_home", args=[slug]), "back_name": "Back",
        "button": "Next" if event.is_draft else "Save",
        "have_a_place": places(event).count() if page == "when" else 0,
    })


@never_cache
@login_required
def what(request, slug):
    return _question(request, slug, "what")


@never_cache
@login_required
def when(request, slug):
    return _question(request, slug, "when")


@never_cache
@login_required
def who(request, slug):
    return _question(request, slug, "who")


# --- From a draft to the website, and back ------------------------------------------------------------


@never_cache
@login_required
def check(request, slug):
    """The last page of a new event: a look at the answers, and the button that puts it on the website. For an event that
    waits, an admin says yes here, or sends it back."""
    event = event_for(request.user, slug, "edit_event")
    if not event.is_draft:
        return redirect("event_home", slug)
    return render(request, "events/check.html", {
        "event": event, "answers": answers_of(event), "needs_a_yes": services.needs_a_yes(event, request.user),
        "decides": bool(event.asked_at) and is_admin(request.user), "send_back": SendBackForm(),
    })


@login_required
@require_POST
def publish(request, slug):
    event = event_for(request.user, slug, "edit_event")
    with _told(request, f"{event.title} is on the website."):
        services.publish(event, request.user)
    return redirect("event_home", slug)


@login_required
@require_POST
def ask(request, slug):
    event = event_for(request.user, slug, "edit_event")
    with _told(request, "Asked. The admins got an email, and you get one when they have looked."):
        services.ask(event, request.user)
    return redirect("event_home", slug)


@admins_only
@require_POST
def send_back(request, slug):
    event = event_for(request.user, slug)
    with _told(request, "Sent back. The organiser gets an email with your note."):
        services.send_back(event, request.user, " ".join(request.POST.get("note", "").split()))
    return redirect("manage")


@login_required
@require_POST
def hide(request, slug):
    event = event_for(request.user, slug, "edit_event")
    with _told(request, f"{event.title} is off the website. It is a draft again."):
        services.hide(event)
    return redirect("event_home", slug)


@never_cache
@login_required
def cancel(request, slug):
    """Asks once more, because everyone who signed up sees it."""
    event = event_for(request.user, slug, "edit_event")
    have_a_place = places(event).count()
    form = CancelForm(request.POST or None, have_a_place=have_a_place)
    if request.method == "POST" and form.is_valid():
        with _told(request, f"{event.title} is cancelled."):
            services.cancel(event, **form.cleaned_data)
        return redirect("event_home", slug)
    return render(request, "events/cancel.html", {"event": event, "form": form, "have_a_place": have_a_place})


@login_required
@require_POST
def delete(request, slug):
    event = event_for(request.user, slug, "edit_event")
    try:
        services.delete_draft(event)
    except services.NotAllowed as why:
        messages.error(request, str(why))
        return redirect("event_home", slug)
    messages.success(request, f"The draft {event.title} is deleted.")
    return redirect("manage" if may_start_events(request.user) else "my_events")


# --- What an event has, and the kinds of event: for admins ----------------------------------------------


@never_cache
@admins_only
def blocks(request, slug):
    """A switch for each thing the event can have. Picking a kind sets them all, and nothing is saved before Save."""
    event = event_for(request.user, slug)
    kind = get_object_or_404(EventKind, slug=request.POST.get("kind") or request.GET.get("kind") or event.kind_id)
    start = kind if "kind" in request.GET else event
    form = BlocksForm(request.POST or None, on=start.blocks, initial={"kl_only": start.kl_only})
    if request.method == "POST" and form.is_valid():
        try:
            services.set_blocks(event, form.names, kind=kind, kl_only=form.cleaned_data["kl_only"])
        except services.NotAllowed as why:
            form.add_error(None, str(why))
        else:
            messages.success(request, "Saved.")
            return redirect("event_home", slug)
    return render(request, "events/blocks.html", {"event": event, "form": form, "kind": kind, "kinds": EventKind.objects.filter(is_offered=True),
                                                  "is_new_set": "kind" in request.GET})


@never_cache
@admins_only
def kinds(request):
    rows = [(kind, [BLOCKS[name].label for name in kind.blocks if name in BLOCKS]) for kind in EventKind.objects.all()]
    return render(request, "events/kinds.html", {"rows": rows})


@never_cache
@admins_only
def kind(request, slug=None):
    """Change a kind of event, or add one."""
    row = get_object_or_404(EventKind, slug=slug) if slug else EventKind()
    form = KindForm(request.POST or None, on=row.blocks, instance=row)
    if request.method == "POST" and form.is_valid():
        row = form.save(commit=False)
        row.blocks = form.names
        try:
            services.save_kind(row)
        except services.NotAllowed as why:
            form.add_error(None, str(why))
        else:
            messages.success(request, f"{row.name} is saved. New events of this kind start like this.")
            return redirect("event_kinds")
    return render(request, "events/kind.html", {"form": form, "is_new": not slug})


# --- Questions at sign-up, and the report --------------------------------------------------------------


@never_cache
@login_required
def questions(request, slug):
    event = event_for(request.user, slug, "edit_event", "questions")
    if request.method == "POST":
        question = get_object_or_404(event.questions, pk=request.POST.get("question"))
        services.move_question(question, up=request.POST.get("move") == "up")
        return redirect("event_questions", slug)
    return render(request, "events/questions.html", {"event": event, "questions": event.questions.all(), "is_locked": event.has_answers()})


@never_cache
@login_required
def question(request, slug, pk=None):
    """Change a question, or add one. Once people have answered, only what doesn't break their answers can change."""
    event = event_for(request.user, slug, "edit_event", "questions")
    row = get_object_or_404(event.questions, pk=pk) if pk else Question(event=event)
    form = QuestionForm(request.POST or None, instance=row)
    if request.method == "POST" and form.is_valid():
        services.save_question(form.save(commit=False))
        messages.success(request, "Saved.")
        return redirect("event_questions", slug)
    return render(request, "events/question.html", {"event": event, "form": form, "question": row, "is_locked": event.has_answers()})


@login_required
@require_POST
def question_delete(request, slug, pk):
    event = event_for(request.user, slug, "edit_event", "questions")
    with _told(request, "The question is deleted."):
        services.delete_question(get_object_or_404(event.questions, pk=pk))
    return redirect("event_questions", slug)


@never_cache
@login_required
def report_details(request, slug):
    """What the report says besides its numbers."""
    event = event_for(request.user, slug, "edit_event", "report")
    form = ReportForm(request.POST or None, instance=copy(event))
    if request.method == "POST" and form.is_valid():
        services.change(event, **form.cleaned_data)
        messages.success(request, "Saved.")
        return redirect("event_report", slug)
    return render(request, "events/ask.html", {"form": form, "heading": "What the report says", "title": event.title,
                                               "back_url": reverse("event_report", args=[slug]), "back_name": "Report", "button": "Save"})
