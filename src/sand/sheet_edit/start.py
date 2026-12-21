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
    NOMAD_ID_HEADER,
    SUBBATCH_HEADER,
    coord,
    first_sheet,
    info_column,
    sample_label,
    sheet_structure,
)
from sand.sheet_edit.write import VerifyFailed, Write, WriteRefused, write_cells

DATE_HEADER = 'Date'
START_HEADERS = (DATE_HEADER, 'Project_Name', 'Batch', SUBBATCH_HEADER)

_DATE_RE = re.compile(r'\d{8}')
_TEXT_RE = re.compile(r'"(?:[^"]|"")*"')
_REF_RE = re.compile(r'\$?([A-Za-z]{1,3})\$?(\d+)(?![A-Za-z0-9_(])')


@dataclass(frozen=True)
class StartField:
    header: str
    values: list[str]  # the samples' values, each once, in sheet order
    why_kept: str  # why it can't be changed; '' when it can

    @property
    def editable(self) -> bool:
        return not self.why_kept


def start_fields(xlsx: bytes) -> list[StartField]:
    """The fields the sheet has, in START_HEADERS' order."""
    ws = first_sheet(xlsx)
    structure = sheet_structure(ws)
    fields, probe = [], []
    for header in START_HEADERS:
        column = info_column(structure.columns, header)
        if column is None:
            continue
        cells = [ws.cell(s.row, column).value for s in structure.samples]
        values = list(dict.fromkeys(sample_label(v) or '' for v in cells))
        why = _why_kept(cells, values) or _not_in_nomad_ids(ws, structure, column)
        fields.append(StartField(header, values, why))
        if not why:
            probe += [Write(s.row, column, _other(cells[0])) for s in structure.samples]
    # Excel's stored Nomad IDs prove sand's calculator before it writes:
    # without them no field can change
    try:
        write_cells(xlsx, probe, verified=False)
    except WriteRefused:
        why = "sand can't recalculate this Excel's Nomad IDs"
        fields = [
            f if f.why_kept else StartField(f.header, f.values, why) for f in fields
        ]
    return fields


def _not_in_nomad_ids(ws, structure, column: int) -> str:
    """Why the samples' Nomad IDs would not follow the field: each must
    be a formula reading the field's cell on its row."""
    nomad_id = info_column(structure.columns, NOMAD_ID_HEADER)
    if nomad_id is None:
        return 'this Excel has no Nomad ID column'
    for s in structure.samples:
        formula = ws.cell(s.row, nomad_id).value
        if not (isinstance(formula, str) and formula.startswith('=')):
            return 'the Nomad IDs are typed in, not made from it'
        refs = {
            f'{a.upper()}{r}' for a, r in _REF_RE.findall(_TEXT_RE.sub('', formula))
        }
        if coord(s.row, column) not in refs:
            return 'the Nomad IDs are not made from it'
    return ''


def _why_kept(cells: list, values: list[str]) -> str:
    if any(v is None or str(v).strip() == '' for v in cells):
        return 'some samples have no value'
    if any(isinstance(v, str) and v.startswith('=') for v in cells):
        return 'a formula makes it'
    if not all(
        isinstance(v, int | float | str) and not isinstance(v, bool) for v in cells
    ):
        return 'it is an Excel date or a TRUE/FALSE'
    if len(values) > 1:
        return 'the samples differ'
    return ''


def _other(value):
    """A value of the same type, for the probe write."""
    return value + 1 if isinstance(value, int | float) else str(value) + 'x'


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
        column = info_column(structure.columns, header)
        writes += [Write(s.row, column, value) for s in structure.samples]
        changed[column] = [header, field.values[0], value]
    try:
        result = write_cells(xlsx, writes)
    except (WriteRefused, VerifyFailed) as exc:
        raise ValueError(str(exc)) from exc
    # "1.0" for 1 writes nothing: only what the Excel now holds counts
    written = {c.column for c in result.changes}
    return result.xlsx, {
        h: [old, new] for col, (h, old, new) in changed.items() if col in written
    }


def _is_date(value: str) -> bool:
    if not _DATE_RE.fullmatch(value):
        return False
    try:
        datetime.datetime.strptime(value, '%Y%m%d')
    except ValueError:
        return False
    return True
