"""The Experiment Info fields a new draft can start with other values:
Date, Project_Name, Batch, Subbatch. The Nomad IDs are made from them, so
a draft with a new date (or batch) gets samples NOMAD has not seen.

Each is a column with a value per sample; one can be changed only while
every sample holds the same value, and the new value goes to every
sample. The Nomad ID formulas are recomputed by `write_cells`.
"""

import datetime
import re
from dataclasses import dataclass

from sand.sheet_edit.workbook import (
    SUBBATCH_HEADER,
    first_sheet,
    info_column,
    sample_label,
    sheet_structure,
)
from sand.sheet_edit.write import Write, WriteRefused, write_cells

DATE_HEADER = 'Date'
START_HEADERS = (DATE_HEADER, 'Project_Name', 'Batch', SUBBATCH_HEADER)

_DATE_RE = re.compile(r'\d{8}')


@dataclass(frozen=True)
class StartField:
    header: str
    values: list[str]  # the samples' values, each once, in sheet order
    # one value, typed in (not a formula, not an Excel date)
    editable: bool


def start_fields(xlsx: bytes) -> list[StartField]:
    """The fields the sheet has, in START_HEADERS' order."""
    ws = first_sheet(xlsx)
    structure = sheet_structure(ws)
    fields = []
    for header in START_HEADERS:
        column = info_column(structure.columns, header)
        if column is None:
            continue
        cells = [ws.cell(s.row, column).value for s in structure.samples]
        values = list(dict.fromkeys(sample_label(v) or '' for v in cells))
        typed = all(
            isinstance(v, int | float | str)
            and not isinstance(v, bool)
            and not str(v).startswith('=')
            for v in cells
        )
        fields.append(
            StartField(header, values, typed and len(values) == 1 and values[0] != '')
        )
    return fields


def with_start_fields(xlsx: bytes, new: dict[str, str]) -> tuple[bytes, dict]:
    """The sheet with each field in `new` set on every sample, and what
    changed: {header: [old, new]}. ValueError says why a value is refused;
    nothing is written then."""
    ws = first_sheet(xlsx)
    structure = sheet_structure(ws)
    fields = {f.header: f for f in start_fields(xlsx)}
    writes, changed = [], {}
    for header, raw in new.items():
        field = fields.get(header)
        if field is None or not field.editable:
            raise ValueError(f'{header} can not be changed in this Excel')
        value = ' '.join(str(raw).split())
        if not value:
            raise ValueError(
                f'{header} can not be empty: the Nomad IDs are made from it'
            )
        if header == DATE_HEADER and not _is_date(value):
            raise ValueError(
                f'{header} is a day as YYYYMMDD, e.g. 20261221; not {value!r}'
            )
        if value == field.values[0]:
            continue
        column = info_column(structure.columns, header)
        writes += [Write(s.row, column, value) for s in structure.samples]
        changed[header] = [field.values[0], value]
    if not writes:
        return xlsx, {}
    try:
        return write_cells(xlsx, writes).xlsx, changed
    except WriteRefused as exc:
        raise ValueError(str(exc)) from exc


def _is_date(value: str) -> bool:
    if not _DATE_RE.fullmatch(value):
        return False
    try:
        datetime.datetime.strptime(value, '%Y%m%d')
    except ValueError:
        return False
    return True
