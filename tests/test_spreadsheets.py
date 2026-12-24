"""Writing and reading Excel files: one way for every file of the website."""

import re
from datetime import UTC, date, datetime
from io import BytesIO

import pytest
from openpyxl import Workbook, load_workbook

from home.exports import build_export
from events.models import Question
from hackathon import imports, services
from hackathon.models import ImportUpload
from registrations.services import register
from spreadsheets.reading import NotExcel, column_name, match_columns, plain, read_table, sheet_names
from spreadsheets.writing import Book
from teams.models import Team
from tests.excel import rows_of, xlsx
from tests.source import source_files


def opened(book, sheet=None):
    file = load_workbook(BytesIO(book.content()))
    return file[sheet] if sheet else file.worksheets[0]


def as_typed(rows) -> BytesIO:
    """A file where every cell is text, also one that starts with an equals sign."""
    file = Workbook()
    for r, row in enumerate(rows, start=1):
        for c, value in enumerate(row, start=1):
            cell = file.active.cell(r, c, value)
            cell.data_type = "s"
    buffer = BytesIO()
    file.save(buffer)
    return buffer


# --- Writing ------------------------------------------------------------------------------------


def test_every_sheet_has_the_same_look():
    book = Book()
    book.add("Rooms", ["Room", "What is in it"], [["L502", "x" * 80], ["L503", None]], note="Three rooms are still empty")
    sheet = opened(book)
    assert [cell.value for cell in sheet[1]] == ["Three rooms are still empty", None]
    assert [cell.value for cell in sheet[2]] == ["Room", "What is in it"] and sheet["A3"].value == "L502"
    assert sheet["A2"].fill.fgColor.rgb == "00003049" and sheet["A2"].font.bold and not sheet["A3"].font.bold
    assert sheet.freeze_panes == "A3" and sheet.print_title_rows == "$2:$2"  # the headings stay, on the screen and on paper
    assert (sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width) == (10, 50)
    assert sheet.page_setup.orientation == "landscape" and sheet.sheet_properties.pageSetUpPr.fitToPage


def test_what_people_typed_stays_as_they_typed_it():
    book = Book()
    typed = ["=1+1", "#N/A", "One line\x0bthe next", "007"]
    book.add("Answers", ["=Heading", "B", "C", "KL ID"], [typed, [None, "", 3, 2300031011]], text_columns=["KL ID"])
    sheet = opened(book)
    assert [cell.value for cell in sheet[2]] == ["=1+1", "#N/A", "One linethe next", "007"]
    assert {cell.data_type for cell in [*sheet[1], *sheet[2]]} == {"s"}  # no formulas and no errors
    assert sheet["C3"].value == 3 and sheet["D3"].value == "2300031011" and sheet["D3"].number_format == "@"


def test_times_are_the_ones_in_india():
    book = Book()
    book.add("Times", ["At", "On"], [[datetime(2026, 12, 23, 20, 30, tzinfo=UTC), date(2026, 12, 24)]])
    sheet = opened(book)
    assert sheet["A2"].value == datetime(2026, 12, 24, 2, 0) and sheet["A2"].number_format == "d mmm yyyy, h:mm AM/PM"
    assert sheet["B2"].value.date() == date(2026, 12, 24) and sheet["B2"].number_format == "d mmm yyyy"
    assert (sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width) == (23, 13)  # as long as they look, not as stored
    assert sheet["A2"].alignment.horizontal == "left"


def test_columns_that_are_empty_can_stay_out():
    book = Book()
    book.add("Teams", ["Team", "Room", "Mentor"], [["Rockets", "", "Dr. A"], ["Comets", None, ""]], if_filled=["Room", "Mentor"])
    assert rows_of(book.content()) == [("Team", "Mentor"), ("Rockets", "Dr. A"), ("Comets", None)]


def test_a_sheet_to_fill_in_keeps_ids_as_text_and_has_room_for_them():
    book = Book()
    book.add("Fill this in", ["KL ID"], [], text_columns=["KL ID"], wide_enough_for=[["2300031011@kluniversity.in"]])
    column = opened(book).column_dimensions["A"]
    assert column.number_format == "@" and column.width == 28


@pytest.mark.parametrize(("title", "name"), [
    ("R1 Idea: yes/no?", "R1 Idea yesno"), ("R2 The judges'", "R2 The judges"), ("R3 " + "long " * 10, "R3 long long long long long lon"),
])
def test_a_sheet_is_called_what_excel_allows(title, name):
    book = Book()
    book.add(title, ["A"], [])
    assert load_workbook(BytesIO(book.content())).sheetnames == [name]


# --- Reading ------------------------------------------------------------------------------------


def test_a_sheet_is_read_as_text_with_the_row_numbers_of_excel():
    file = xlsx([["What we have"], [], ["Name", "Year", "Born", None], ["Asha Rao", 3.0, datetime(2005, 6, 15), None], [], [" Ravi ", "2", None, "left over"]])
    table = read_table(file.getvalue(), heading_row=3)
    assert table.headings == ["Name", "Year", "Born", ""]
    assert table.rows == [["Asha Rao", "3", "2005-06-15", ""], ["Ravi", "2", "", "left over"]] and table.numbers == [4, 6]
    assert read_table(file).headings == ["What we have", "", "", ""]  # the first row that is not empty
    assert read_table(xlsx([])) == ([], [], [])


def test_one_sheet_of_many_and_what_is_no_excel():
    file = xlsx([["A"]], sheets={"People": [["Name"], ["Asha"]]})
    assert sheet_names(file.getvalue()) == ["Sheet1", "People"]
    assert read_table(file.getvalue(), "People").rows == [["Asha"]] and read_table(file.getvalue(), "Gone").headings == ["A"]
    for read in (sheet_names, read_table):
        with pytest.raises(NotExcel, match="could not be read as Excel"):
            read(b"name,email\n")


def test_a_cell_merged_down_counts_for_every_row_it_covers():
    file = Workbook()
    for row in (["Our teams", None], ["Team", "Name"], ["Rockets", "Asha"], [None, "Ravi"], ["Comets", "Kiran"]):
        file.active.append(row)
    file.active.merge_cells("A3:A4")
    file.active.merge_cells("A1:B1")
    buffer = BytesIO()
    file.save(buffer)
    assert read_table(buffer, heading_row=2).rows == [["Rockets", "Asha"], ["Rockets", "Ravi"], ["Comets", "Kiran"]]
    assert read_table(buffer).headings == ["Our teams", ""]


def test_a_column_is_known_by_its_heading_however_it_is_written():
    spellings = {"email": ["email", "e mail"], "student_id": ["kl id"]}
    assert match_columns(["E-Mail", "Email", "KL  ID.", "Food?"], spellings, {"Food": "q:food"}) == {0: "email", 2: "student_id", 3: "q:food"}
    assert plain(" KL-ID (new) ") == "kl id new" and column_name(27, []) == "AB (column 28): (no header)"


# --- With the rest of the website -----------------------------------------------------------------


@pytest.fixture
def uploaded(make_event, organiser):
    def upload(rows, **details):
        return ImportUpload.objects.create(event=make_event(kind="hackathon"), kind="students", user=organiser, filename="a.xlsx",
                                           content=as_typed(rows).getvalue(), **details)

    return upload


def test_words_that_start_with_an_equals_sign_get_in(uploaded):
    item = uploaded([["Name", "KL ID", "Team name", "Project title"], ["Asha Rao", "2300000001", "Rockets", "= love"]])
    headings, _, _ = imports.read_item(item)
    imports.run_import(item, imports.auto_match(headings, imports.targets(item.event, "students")), None, item.user)
    assert Team.objects.get().project_title == "= love"


def test_the_file_of_skipped_rows_runs_nothing(uploaded):
    item = uploaded([["Name", "KL ID"], ['=HYPERLINK("http://bad.example")', "0070"]], result={"skipped": {"2": ["The ID is too short."]}})
    sheet = load_workbook(BytesIO(imports.skipped_rows(item))).active
    assert [cell.value for cell in sheet[2]] == [2, "The ID is too short.", '=HYPERLINK("http://bad.example")', "0070"]
    assert sheet["C2"].data_type == "s"


def test_a_strange_character_in_an_answer_stops_no_download(event, make_person, organiser):
    Question.objects.create(event=event, key="why", label="Why?", kind="long_text")
    register(event=event, person=make_person(), answers={"why": "One line\x0bthe next"})
    assert rows_of(build_export(event, "registrations", organiser)[1])[1][-1] == "One linethe next"


def test_an_import_takes_a_file_or_what_was_read_from_it(make_event):
    rows = [["Name", "KL ID"], ["Asha Rao", "2300000001"]]
    first, second = make_event(kind="hackathon"), make_event(kind="hackathon")
    assert services.import_students(first, xlsx(rows)).created == services.import_students(second, read_table(xlsx(rows))).created == 1


def test_only_this_module_knows_about_excel():
    knows = {path for path, text in source_files().items() if re.search(r"^\s*(from|import) openpyxl", text, re.M)}
    assert knows == {"spreadsheets/reading.py", "spreadsheets/writing.py"}
