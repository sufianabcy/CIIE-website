"""Excel sheets: the sample file of each one, people from other colleges, and what a sheet does to the teams there are."""

from io import BytesIO

import pytest
from django.urls import reverse
from openpyxl import load_workbook

from events.models import Question
from hackathon.imports import kinds_for
from hackathon.models import FieldDefinition, ImportUpload
from people.models import Person
from tests.test_team_import import xlsx

pytestmark = pytest.mark.django_db


@pytest.fixture
def run(client, make_event, admin_user):
    """An event of this kind, with an admin signed in, who may upload every sheet."""

    def make(kind, **details):
        client.force_login(admin_user)
        return make_event(kind=kind, title=f"{kind.title()} one", team_size_min=2, team_size_max=4, **details)

    return make


@pytest.fixture
def upload(client):
    """The address of the steps for a sheet that was just uploaded."""

    def send(event, kind, rows):
        return client.post(reverse("hackathon_upload", args=[event.slug, kind]), {"file": xlsx(rows)})["Location"]

    return send


@pytest.fixture
def sample(client):
    """The sheets of a sample file, by name."""

    def get(event, kind):
        answer = client.get(reverse("hackathon_template", args=[event.slug, kind]))
        assert answer.status_code == 200
        return {sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)] for sheet in load_workbook(BytesIO(answer.content))}

    return get


# --- The sample files -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind, kl_only", [("session", True), ("ideathon", False), ("pitching", True), ("hackathon", True)])
def test_the_samples_of_an_event_fit_it_and_each_other(client, run, sample, upload, kind, kl_only):
    """Every heading is read as its own column, and the examples can be uploaded one after the other."""
    event = run(kind, kl_only=kl_only)
    Question.objects.create(event=event, key="food", label="What do you eat (veg or not)?", kind="choice", options=["Veg", "Non-veg"])
    Question.objects.create(event=event, key="team", label="Team name", kind="short_text")  # as another column is called
    FieldDefinition.objects.create(event=event, applies_to="student", key="shirt", label="T-shirt size", kind="choice", choices=["S", "M"])
    if event.has("judges"):
        event.rounds.create(name="First look")
    for sheet in ("rooms", "faculty", "people", "students", "teams", "allocations"):
        if sheet not in kinds_for(event, admin=True):
            continue
        sheets = sample(event, sheet)
        headings, *examples = sheets["Example"]
        assert sheets["Fill this in"] == [headings] and examples
        steps = upload(event, sheet, sheets["Example"])
        page = client.get(steps)
        assert page.context["errors"] == [] and all(column["target"] for column in page.context["columns"]), sheet
        asked = {target.label for target in page.context["targets"] if target.required}
        assert len(asked) == sum(heading.endswith(" *") for heading in headings)
        checked = client.post(steps, {"action": "check"})
        assert checked.context["problems"] == [] and checked.context["warnings"] == [], sheet
        client.post(steps, {"action": "import"})
        assert ImportUpload.objects.latest("pk").result["skipped"] == {}, sheet
    assert event.registrations.exclude(answers={}).count() == (3 if event.has("questions") else 0)
    assert event.jobs.volunteers().exists() and event.jobs.organisers().exists()
    if event.has("teams"):
        assert set(event.teams.values_list("name", flat=True)) == {"Bright Minds", "Green Loop"}
        assert event.rounds.get().assignments.get().team.name == "Bright Minds"


def test_a_sample_asks_for_what_its_event_needs(run, sample):
    session, ideathon = run("session", kl_only=True), run("ideathon", kl_only=False)
    assert sample(session, "students")["Fill this in"] == [["Name *", "KL ID *", "Email", "Phone", "Branch", "Year"]]
    headings = sample(ideathon, "students")["Fill this in"][0]
    assert headings[:4] == ["Name *", "Email", "Phone", "KL ID"] and "College" in headings and "Team name" in headings
    # What few sheets need is on the last sheet only, so that nobody has to look past it.
    explained = {row[0]: row[1:] for row in sample(ideathon, "students")["What goes in"]}
    assert "Team number" not in headings and explained["Team number"][0] == "Add it if you need it"
    assert explained["KL ID"][1] == explained["Email"][1] == "An email or a KL ID: one of the two tells people apart."
    people = sample(ideathon, "people")
    assert people["Fill this in"] == [["Name *", "Role *", "Employee ID", "KL ID", "Email", "Phone"]]
    assert [row[1] for row in people["Example"][1:]] == ["Organiser", "Volunteer"]
    assert ["Take attendance", "Add it if you need it", "Yes/No, for organisers and volunteers"] in people["What goes in"]


def test_a_question_is_explained_with_its_answers(run, sample):
    event = run("ideathon")
    for key, kind, options in (("food", "choice", ["Veg", "Non-veg"]), ("classes", "multi_choice", ["Drawing", "Talking"]), ("first", "yes_no", []),
                               ("people", "number", []), ("work", "link", []), ("why", "long_text", [])):
        Question.objects.create(event=event, key=key, label=key.title(), kind=kind, options=options)
    sheets = sample(event, "students")
    explained = {row[0]: row[2] for row in sheets["What goes in"]}
    assert explained["Food"] == "One of these: Veg, Non-veg" and explained["First"] == "Yes or No"
    assert explained["Classes"] == "One or more of these, with commas between them: Drawing, Talking"
    example = dict(zip(*sheets["Example"][:2]))
    assert (example["Food"], example["Classes"], example["First"], example["People"]) == ("Veg", "Drawing", "Yes", "2")


def test_the_upload_page_has_a_sample_for_every_sheet(client, run, make_person):
    event = run("ideathon")
    page = client.get(reverse("hackathon_import_start", args=[event.slug])).content.decode()
    for kind in kinds_for(event, admin=True):
        assert reverse("hackathon_template", args=[event.slug, kind]) in page
    assert client.get(reverse("hackathon_template", args=[event.slug, "rooms"])).status_code == 404  # an ideathon has none
    assert client.get(reverse("hackathon_template", args=[event.slug, "nothing"])).status_code == 404
    client.force_login(make_person())
    assert client.get(reverse("hackathon_template", args=[event.slug, "students"])).status_code == 403


# --- People from other colleges -------------------------------------------------------------------------------------------


def test_people_without_a_kl_id_come_by_their_email(client, run, upload):
    event = run("ideathon", kl_only=False)
    rows = [["Name", "Email", "College", "Team name"], ["Neha Joshi", "neha@example.com", "VIT-AP", "Rocket"],
            ["Asha Rao", "2300000101@kluniversity.in", "KL University", "Rocket"], ["Imran Khan", "", "SRM", ""]]
    steps = upload(event, "students", rows)
    assert client.get(steps).context["errors"] == []
    assert client.post(steps, {"action": "check"}).context["problems"] == [(4, ["Row 4: no KL ID and no email."])]
    done = client.post(steps, {"action": "import"}, follow=True).content.decode()
    assert "2 people added, 0 updated." in done
    neha, asha = Person.objects.get(email="neha@example.com"), Person.objects.get(student_id="2300000101")  # a KL email tells the ID
    assert (neha.institution, neha.student_id) == ("VIT-AP", "")
    assert {member.registration.person for member in event.teams.get().members.all()} == {neha, asha}
    # The same sheet again: nobody is added twice.
    steps = upload(event, "students", rows[:3])
    client.post(steps, {"action": "check"}), client.post(steps, {"action": "import"})
    assert ImportUpload.objects.latest("pk").result["summary"] == "0 people added, 2 updated."
    assert event.registrations.count() == 2


def test_an_event_for_kl_people_asks_for_the_id(client, run, upload):
    event = run("pitching", kl_only=True)
    page = client.get(upload(event, "students", [["Name", "Email", "College"], ["Neha Joshi", "neha@example.com", "VIT-AP"]]))
    assert page.context["errors"] == ['"KL ID" is required, but no column is matched to it.']
    assert "College" not in [target.label for target in page.context["targets"]]


# --- Teams that are there already -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["ideathon", "hackathon"])
def test_an_empty_team_column_is_pointed_out(client, run, upload, kind):
    """The sample has a column for teams, whether somebody writes in it or not."""
    event = run(kind)
    headings = ["Name", "KL ID", "Team name"]
    steps = upload(event, "students", [headings, ["Asha Rao", "2300000101", "Rocket"], ["Ravi Kumar", "2300000102", "Rocket"]])
    client.post(steps, {"action": "check"}), client.post(steps, {"action": "import"})
    steps = upload(event, "students", [headings, ["Asha Rao", "2300000101", ""], ["Ravi Kumar", "2300000102", ""]])
    assert client.get(steps).context["warnings"] == [
        'The column "Team name" is empty, so 2 of these people would be taken out of the team they are in. '
        'To leave every team as it is, choose "Skip this column" for it.']
    skipped = {"col_0": "name", "col_1": "student_id", "col_2": ""}
    checked = client.post(steps, {"action": "check", **skipped})
    assert not any("is empty" in warning for warning in checked.context["warnings"])
    client.post(steps, {"action": "import", **skipped})
    assert event.teams.get().members.count() == 2
    # One empty cell among others means what it says.
    steps = upload(event, "students", [headings, ["Asha Rao", "2300000101", "Rocket"], ["Ravi Kumar", "2300000102", ""]])
    assert client.get(steps).context["warnings"] == [] and client.get(steps).context["leaving"] == 1
    client.post(steps, {"action": "check"}), client.post(steps, {"action": "import"})
    assert event.teams.get().members.count() == 1


def test_words_for_people_who_are_no_students(client, run, upload):
    event = run("ideathon", kl_only=False)
    rows = [["Name", "Email", "Team name"], ["Neha Joshi", "neha@example.com", "Rocket"], ["Imran Khan", "imran@example.com", ""]]
    steps = upload(event, "students", rows)
    page = client.get(steps).content.decode()
    assert "1 person has no team name and will be listed under Not in a team yet." in page
    assert "remove people who are not in this sheet" in page and "student" not in page.split("The list you have now")[1].split("</section>")[0]
    client.post(steps, {"action": "check"}), client.post(steps, {"action": "import"})
    steps = upload(event, "students", [rows[0], rows[1]])
    page = client.post(steps, {"action": "check", "old_list": "replace"}).content.decode()
    assert "Replace: 1 person not in this sheet will be removed from this event" in " ".join(page.split())
