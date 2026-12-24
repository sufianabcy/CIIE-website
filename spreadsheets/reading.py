"""One way to read an Excel file that somebody uploads: its sheets, its rows as text, and what is in which column."""

import datetime
import unicodedata
from io import BytesIO
from typing import NamedTuple

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter


class NotExcel(Exception):
    def __init__(self):
        super().__init__("That file could not be read as Excel (.xlsx).")


class Table(NamedTuple):
    """What a sheet holds, without its empty rows. Every value is text."""

    headings: list[str]
    rows: list[list[str]]
    numbers: list[int]  # which row of the sheet each one is


def _open(file, **options):
    """file: what an upload holds, or the upload itself."""
    try:
        return load_workbook(BytesIO(bytes(file)) if isinstance(file, (bytes, memoryview)) else file, **options)
    except Exception as exc:  # damaged, or something else than Excel: openpyxl fails in many ways
        raise NotExcel from exc


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        value = value.date() if value.time() == datetime.time() else value
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _all_rows(sheet) -> list[list]:
    """Every row, with a cell that is merged down several rows (a team name typed once for all its members) copied into each
    row it covers. A cell merged across one row only (a title) stays in its first column."""
    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    for merged in sheet.merged_cells.ranges:
        if merged.min_row == merged.max_row:
            continue
        value = sheet.cell(merged.min_row, merged.min_col).value
        for row in rows[merged.min_row - 1:merged.max_row]:
            row[merged.min_col - 1:merged.max_col] = [value] * len(row[merged.min_col - 1:merged.max_col])
    return rows


def sheet_names(file) -> list[str]:
    return _open(file, read_only=True).sheetnames


def read_table(file, sheet_name="", heading_row=0) -> Table:
    """One sheet of a file: this one or the first, with its headings in this row or in the first one that is not empty."""
    book = _open(file, data_only=True)  # not read-only, because then openpyxl doesn't say which cells are merged
    sheet = book[sheet_name] if sheet_name in book.sheetnames else book.worksheets[0]
    lines = [(number, list(map(_text, row))) for number, row in enumerate(_all_rows(sheet), start=1) if number >= heading_row]
    lines = [(number, row) for number, row in lines if any(row)]
    if not lines:
        return Table([], [], [])
    (_, headings), *lines = lines
    while not headings[-1]:
        headings = headings[:-1]
    width = max([len(headings)] + [len(row) for _, row in lines])
    pad = lambda row: row + [""] * (width - len(row))  # noqa: E731
    return Table(pad(headings), [pad(row) for _, row in lines], [number for number, _ in lines])


def column_letter(i) -> str:
    """What Excel calls a column. Here the first one is 0."""
    return get_column_letter(i + 1)


def column_name(i, headings) -> str:
    """How a page calls a column, so that somebody finds it in Excel."""
    heading = headings[i] if i < len(headings) else ""
    return f"{column_letter(i)} (column {i + 1}): {heading or '(no header)'}"


def plain(text) -> str:
    """A heading or a word without what people write differently: capitals, spaces and signs. Letters of every script stay."""
    text = unicodedata.normalize("NFKC", str(text or "")).lower()
    return " ".join("".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text).split())


def match_columns(headings, spellings, also=None) -> dict[int, str]:
    """{column: field} for the headings we know, the first of each field. spellings: {field: the ways to write it}, in plain
    words. also: {another spelling: field}."""
    fields = {}
    for field, ways in spellings.items():
        for way in ways:
            fields.setdefault(way, field)
    for way, field in (also or {}).items():
        fields.setdefault(plain(way), field)
    columns = {}
    for i, heading in enumerate(headings):
        field = fields.get(plain(heading))
        if field and field not in columns.values():
            columns[i] = field
    return columns
