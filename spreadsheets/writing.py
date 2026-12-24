"""One way to write an Excel file, so that every file of the website looks the same: headings in the website's navy that stay
in sight, columns wide enough to read, the time in India, and all columns on one page when it is printed.

What people typed stays as they typed it: it never runs as a formula, and a character that Excel can't hold is left out.
"""

import datetime
import re
from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE as NOT_FOR_EXCEL
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.page import PageMargins
from openpyxl.worksheet.properties import PageSetupProperties

TEXT, MOMENT, DAY = "@", "d mmm yyyy, h:mm AM/PM", "d mmm yyyy"  # how Excel shows a cell
NAVY = PatternFill("solid", fgColor="003049")
LEFT = Alignment(horizontal="left")
WHITE, BOLD, AMBER = (Font(name="Calibri", bold=True, color=color) for color in ("FFFFFF", "000000", "B45309"))
LINKED = Font(name="Calibri", color="0563C1", underline="single")
NARROWEST, WIDEST = 10, 50  # columns, in characters
LOOK_AT = 200  # the rows that decide how wide a column is


def _put(cell, value, *, as_text=False) -> None:
    if isinstance(value, datetime.datetime) and timezone.is_aware(value):
        value = timezone.localtime(value).replace(tzinfo=None)
    if as_text and value is not None:
        value = str(value)
    cell.value = NOT_FOR_EXCEL.sub("", value) if isinstance(value, str) else value
    if isinstance(value, str):
        cell.data_type = "s"  # openpyxl takes "=1+1" for a formula and "#N/A" for an error
    if as_text:
        cell.number_format = TEXT
    elif isinstance(value, datetime.date):
        cell.number_format = MOMENT if isinstance(value, datetime.datetime) else DAY
        cell.alignment = LEFT  # under its heading, and not against the words in the next column


def _long(value) -> int:
    """How many characters Excel needs to show it."""
    if isinstance(value, datetime.date):
        return len("23 Dec 2026, 10:30 AM" if isinstance(value, datetime.datetime) else "23 Dec 2026")
    return len(str(value or ""))


def _name(title) -> str:
    """The title as Excel takes it for a sheet."""
    return NOT_FOR_EXCEL.sub("", re.sub(r"[\[\]:*?/\\]", "", title))[:31].strip("' ")


class Book:
    """An Excel file in the making."""

    def __init__(self):
        self._book = Workbook()
        self._book.remove(self._book.active)

    def add(self, title, headings, rows, *, text_columns=(), links=(), if_filled=(), note="", wide_enough_for=()) -> None:
        """A sheet of rows with a heading over each column.

        text_columns: the ones that stay text, such as a KL ID. links: the ones with web addresses, to open with a click.
        if_filled: the ones that are left out while they are empty in every row. note: a line above the headings.
        wide_enough_for: rows like the ones that somebody will type in here.
        """
        rows = [list(row) for row in rows]
        empty = {i for i, heading in enumerate(headings) if heading in if_filled and not any(any(row[i:i + 1]) for row in rows)}
        headings, *rows = ([value for i, value in enumerate(row) if i not in empty] for row in [headings, *rows])
        text, opens = ({column for column, heading in enumerate(headings, start=1) if heading in names} for names in (text_columns, links))
        sheet, top = self._book.create_sheet(_name(title)), 2 if note else 1
        if note:
            _put(sheet["A1"], note)
            sheet["A1"].font = AMBER
        for line, row in enumerate([headings, *rows], start=top):
            for column, value in enumerate(row, start=1):
                cell = sheet.cell(line, column)
                _put(cell, value, as_text=column in text)
                if column in opens and line > top and re.match(r"https?://", str(value)):
                    cell.hyperlink, cell.font = value, LINKED
        for cell in sheet[top]:
            cell.font, cell.fill = WHITE, NAVY
        looked_at = [headings, *rows[:LOOK_AT], *wide_enough_for]
        for column in range(1, len(headings) + 1):
            look = sheet.column_dimensions[get_column_letter(column)]
            longest = max(_long(row[column - 1]) for row in looked_at if column <= len(row))
            look.width = min(max(longest + 2, NARROWEST), WIDEST)
            if column in text:
                look.number_format = TEXT  # also for what is typed in later
        sheet.freeze_panes = f"A{top + 1}"
        self._fit_on_paper(sheet, top)

    def add_words(self, title, lines) -> None:
        """A sheet to read: lines of a word or two, the first one in bold."""
        sheet = self._book.create_sheet(_name(title))
        for number, line in enumerate(lines, start=1):
            for column, value in enumerate(line, start=1):
                _put(sheet.cell(number, column), value)
        sheet["A1"].font = BOLD
        sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width = 70, 40

    @staticmethod
    def _fit_on_paper(sheet, top) -> None:
        sheet.page_setup.orientation, sheet.page_setup.paperSize = "landscape", sheet.PAPERSIZE_A4
        sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0  # as many pages down as it takes
        sheet.page_margins = PageMargins(left=0.3, right=0.3, top=0.4, bottom=0.4)
        sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        sheet.print_title_rows = f"{top}:{top}"

    def content(self) -> bytes:
        buffer = BytesIO()
        self._book.save(buffer)
        return buffer.getvalue()


def download(filename, content) -> HttpResponse:
    response = HttpResponse(content, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
