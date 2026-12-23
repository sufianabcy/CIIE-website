"""One finder answers "who is this?" for every page, so nobody is ever added twice."""

import pytest
from allauth.account.models import EmailAddress

from people import finder
from people.finder import clean_id, find, find_or_create, find_typed, search, taken_by
from people.models import Person


@pytest.fixture
def people(make_person):
    """The five ways someone is already here, each with details that only one page used to know about."""
    asha = find_or_create(name="Asha Rao", student_id="2300012345", email="asha@gmail.com").person  # from a student sheet
    ravi = make_person(full_name="Ravi Kumar", email="ravi@gmail.com", kl_email="2300054321@kluniversity.in", student_id="2300054321")
    mia = make_person(full_name="Mia Das", email="mia@gmail.com", student_id="2300077777")  # an organiser typed both
    kavya = make_person(full_name="Dr. Kavya", email="kavya@gmail.com", kl_email="kavya@kluniversity.in", employee_id="KLF100",
                        kind="faculty", login_id="S7K2M9")
    dev = make_person(full_name="Dev Shah", email="dev@gmail.com")
    EmailAddress.objects.create(user=dev, email="dev.second@gmail.com", verified=True)
    return {"asha": asha, "ravi": ravi, "mia": mia, "kavya": kavya, "dev": dev}


@pytest.mark.parametrize(("details", "who"), [
    ({"student_id": "2300012345"}, "asha"),
    ({"student_id": " 2300012345.0 "}, "asha"),  # an Excel number cell
    ({"email": "2300012345@KLUniversity.in"}, "asha"),
    ({"email": "asha@gmail.com"}, "asha"),  # only written down in the sheet
    ({"email": "RAVI@gmail.com "}, "ravi"),
    ({"email": "2300054321@kluniversity.in"}, "ravi"),
    ({"student_id": "2300054321", "email": "ravi@gmail.com"}, "ravi"),
    ({"email": "2300077777@kluniversity.in"}, "mia"),  # the KL address of her KL ID, never entered anywhere
    ({"employee_id": "klf100"}, "kavya"),
    ({"email": "kavya@kluniversity.in"}, "kavya"),
    ({"employee_id": "KLF100", "email": "kavya@gmail.com"}, "kavya"),
    ({"login_id": "s7k2m9"}, "kavya"),
    ({"email": "dev.second@gmail.com"}, "dev"),  # a second address, proved with a code
    ({"student_id": "2300099999", "email": "dev@gmail.com"}, "dev"),  # an ID nobody has yet
    ({"email": "nobody@gmail.com"}, None),
    ({"student_id": "2300000000"}, None),
    ({}, None),
])
def test_who_is_this(people, details, who):
    match = find(**details)
    assert (match.person, match.problem) == (people[who] if who else None, "")


def test_details_of_two_people_are_a_problem_never_a_guess(people):
    both = find(student_id="2300012345", email="ravi@gmail.com")
    assert both.person is None
    assert both.problem == ("these details belong to different people: the KL ID to Asha Rao (2300012345@kluniversity.in), "
                            "the email to Ravi Kumar (ravi@gmail.com)")
    # The email is Ravi's, but the KL ID typed with it is not.
    assert find(student_id="2300099999", email="ravi@gmail.com").problem == (
        "the email ravi@gmail.com belongs to Ravi Kumar, whose KL ID is 2300054321")
    assert "whose employee ID is KLF100" in find(employee_id="KLF200", email="kavya@gmail.com").problem
    # In a student sheet and at the door the KL ID decides.
    assert find(student_id="2300012345", email="ravi@gmail.com", id_first=True).person == people["asha"]
    assert "whose KL ID is 2300054321" in find(student_id="2300099999", email="ravi@gmail.com", id_first=True).problem


def test_an_address_written_down_for_two_people_needs_an_id_too(people):
    leela = find_or_create(name="Leela Nair", student_id="2300088888", email="asha@gmail.com").person or Person()
    assert leela.pk is None  # the address is already Asha's, whose KL ID is another one
    Person.objects.filter(pk=people["mia"].pk).update(contact_email="asha@gmail.com")
    shared = find(email="asha@gmail.com")
    assert shared.person is None and "is on the list for Asha Rao" in shared.problem and "Mia Das" in shared.problem
    assert find(email="asha@gmail.com", student_id="2300077777").person == people["mia"]
    assert find(email="asha@gmail.com", student_id="2300066666") == finder.Match()  # a new KL ID is someone new
    # Whoever signs in with an address owns it, even when a sheet gives it to somebody else.
    Person.objects.filter(pk=people["mia"].pk).update(contact_email="ravi@gmail.com")
    assert find(email="ravi@gmail.com").person == people["ravi"]


def test_an_address_nobody_proved_is_only_written_down(people):
    EmailAddress.objects.create(user=people["dev"], email="dev.old@gmail.com", verified=False)
    assert finder.owner_of("dev.old@gmail.com") is None and find(email="dev.old@gmail.com").person == people["dev"]
    # Another student's KL address in the wrong row says nothing about whose it is.
    Person.objects.filter(pk=people["asha"].pk).update(contact_email="2300055555@kluniversity.in")
    assert find(email="2300055555@kluniversity.in") == finder.Match()


def test_one_box_takes_any_email_or_id(people):
    for text, who in (("asha@gmail.com", "asha"), ("2300012345", "asha"), ("KLF100", "kavya"), (" s7k2m9 ", "kavya"), ("mia@gmail.com", "mia")):
        assert find_typed(text) == people[who]
    assert find_typed("") is None and find_typed("Asha Rao") is None


def test_the_search_box_finds_by_any_email_id_or_name(people):
    for text in ("2300012345", "2300012345.0", "2300012345@kluniversity.in", "asha@gmail.com", "asha", "23000123"):
        assert search(text) == [people["asha"]]
    assert search("KLF1") == [people["kavya"]] and search("dev.second@gmail.com") == [people["dev"]]
    assert search("as") == [] and search("") == []
    Person.objects.filter(pk=people["asha"].pk).update(is_active=False)
    assert search("2300012345") == []


def test_taken_by_is_someone_else_with_the_same_email_or_id(people):
    asha, mia = people["asha"], people["mia"]
    assert taken_by("student_id", "2300012345") == asha and taken_by("student_id", "2300012345", besides=asha) is None
    assert taken_by("email", "2300077777@kluniversity.in") == mia  # the KL address of her KL ID
    assert taken_by("employee_id", "klf100", besides=asha) == people["kavya"]
    assert taken_by("email", "asha@gmail.com") is None and taken_by("student_id", "") is None  # only written down


def test_new_people_get_the_right_sign_in_email(db):
    student = find_or_create(name=" New  Student ", student_id="2300010001.0", email="new@gmail.com", phone="+91 98765 43210").person
    assert (student.full_name, student.student_id, student.phone) == ("New Student", "2300010001", "919876543210")
    assert (student.email, student.contact_email, student.kind) == ("2300010001@kluniversity.in", "new@gmail.com", "student")
    faculty = find_or_create(name="Dr. New", employee_id="KLF900", email="new.faculty@kluniversity.in", designation="Professor").person
    assert (faculty.email, faculty.kl_email, faculty.kind) == ("new.faculty@kluniversity.in", "new.faculty@kluniversity.in", "faculty")
    assert faculty.designation == "Professor" and student.profile_complete and faculty.profile_complete
    walk_in = find_or_create(name="Walker", email="walker@gmail.com", source=Person.Source.WALK_IN).person
    assert walk_in.email == "walker@gmail.com" and not walk_in.profile_complete and not walk_in.has_usable_password()


def test_adding_someone_already_here_only_fills_what_is_missing(people):
    mia = people["mia"]
    before = Person.objects.count()
    found = find_or_create(name="Wrong Name", student_id="2300077777", email="mia.other@gmail.com", phone="111", branch="CSE")
    mia.refresh_from_db()
    assert found.person == mia and not found.created and Person.objects.count() == before
    assert (mia.full_name, mia.email, mia.phone) == ("Mia Das", "mia@gmail.com", people["mia"].phone)
    assert mia.branch == "CSE" and mia.contact_email == "mia.other@gmail.com"
    # What one student types about another changes nothing.
    find_or_create(name="X", email="dev@gmail.com", student_id="2300060606", branch="ECE", fill=False)
    people["dev"].refresh_from_db()
    assert people["dev"].student_id == "" and people["dev"].branch == ""


def test_problems_are_said_and_nothing_is_saved(people):
    before = Person.objects.count()
    assert find_or_create(name="No Details").problem == "needs an email, KL ID or employee ID"
    assert find_or_create(student_id="2300010002").problem == "no name"
    assert "valid email" in find_or_create(name="Bad", email="not-an-email").problem
    assert "different people" in find_or_create(name="Two", student_id="2300012345", email="ravi@gmail.com").problem
    assert Person.objects.count() == before


@pytest.mark.parametrize("noticed_by", ["the check", "the database"])
def test_two_desks_adding_the_same_person_at_once_make_one(db, monkeypatch, noticed_by):
    other_desk = find_or_create(name="Made By Other Desk", email="walk@example.com").person
    if noticed_by == "the database":  # the other desk saved after this one's check, too
        monkeypatch.setattr(Person, "full_clean", lambda self, **kwargs: None)
    looks = iter([finder.Match()])  # this desk looked just before the other one saved
    real_find = find
    monkeypatch.setattr(finder, "find", lambda **details: next(looks, None) or real_find(**details))
    found = find_or_create(name="Walker", email="walk@example.com", source=Person.Source.WALK_IN)
    assert found.person == other_desk and not found.created and Person.objects.filter(email="walk@example.com").count() == 1


def test_ids_are_cleaned():
    assert clean_id(" 2300000303.0 ") == "2300000303" and clean_id(2300000303) == "2300000303"
    assert clean_id("23.5") == "23.5" and clean_id(None) == ""
