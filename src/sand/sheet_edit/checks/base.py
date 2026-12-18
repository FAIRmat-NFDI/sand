"""What the checks share: the refusal, naming a column and samples,
whether two values are the same."""

import datetime
from decimal import Decimal

from sand.sheet_edit.catalog import (
    Catalog,
    ColumnInfo,
)
from sand.sheet_edit.numbers import (
    value,
)

RowsAndNotes = tuple[tuple[int, ...], tuple[str, ...]]


class Refusal(Exception):
    """Raised inside a check when it fails; ground() turns it into Refused."""


def samples_text(rows: tuple[int, ...], catalog: Catalog) -> str:
    """'all 12 samples', 'samples 1–3', 'sample 7'; a row without a
    label is named 'row 5' (as the catalog says it)."""
    if len(rows) == len(catalog.samples):
        return f'all {len(rows)} samples'
    names = catalog.names(rows)
    if names.startswith('row '):
        return names
    return f'{"sample" if len(rows) == 1 else "samples"} {names}'


def same_value(new: str, stored) -> bool:
    """Is the text the user gave the same as what the cell holds? Numbers
    compare as numbers ('3000' is 3000.0), text exactly, TRUE/FALSE as
    words, dates as ISO text ('2024-03-05'), empty only to empty."""
    given = new.strip()
    if stored is None or (isinstance(stored, str) and not stored.strip()):
        return given == ''
    if isinstance(stored, bool):
        return given.upper() == ('TRUE' if stored else 'FALSE')
    if isinstance(stored, int | float):
        n = value(new)
        return n is not None and n.value == Decimal(str(stored))
    if isinstance(stored, str):
        return given == stored.strip()
    return given in _date_forms(stored)


def _date_forms(stored) -> set[str]:
    """ISO spellings of a date or time cell. Excel keeps a date as a
    midnight datetime, so '2024-03-05' must match it too."""
    if isinstance(stored, datetime.datetime) and stored.time() == datetime.time():
        return {stored.isoformat(), stored.date().isoformat()}
    if isinstance(stored, datetime.date | datetime.time):
        return {stored.isoformat()}
    return set()


def column_name(column: ColumnInfo) -> str:
    """How a column is named in messages: 'Rotation speed [rpm] (2: Spin Coating)'."""
    return f'{column.column.header} ({column.column.section.label})'


def cell_text(v) -> str:
    return '' if v is None else str(v)
