"""O: `old` is what the cell holds, or one of the values when the rows
differ."""

import re
from decimal import Decimal

from sand.sheet_edit.catalog import (
    Catalog,
    ColumnInfo,
)
from sand.sheet_edit.checks.base import Refusal, cell_text, column_name, same_value
from sand.sheet_edit.checks.rows import resolve_rows
from sand.sheet_edit.checks.typed import as_written, converted, said_unit
from sand.sheet_edit.edits import (
    Edit,
    ProposedEdits,
)
from sand.sheet_edit.numbers import (
    convert,
    same_unit,
    value,
)

_LISTED_VALUES = 3  # more distinct values are counted, not listed


def old_problems(
    edit: Edit, target: ColumnInfo, catalog: Catalog, rows: tuple[int, ...]
) -> list[str]:
    """The model's `old` (`_model_old_problems`), else the old value the
    user said (`old_said_problems`)."""
    to_change = rows_not_holding(target, as_written(edit, target), rows)
    return _model_old_problems(edit, target, catalog, to_change) or old_said_problems(
        edit, target, catalog, to_change
    )


def read_old(proposal: ProposedEdits, catalog: Catalog) -> list[list[str]]:
    """The check of each edit's `old` on the sheet the model read it on,
    one list per edit: stored with the answer, for `ground` on another
    sheet, where the cell may hold what a note above wrote."""
    found = []
    for edit in proposal.edits:
        target = catalog.column(edit.target)
        try:
            rows, _ = resolve_rows(edit.rows, catalog)
        except Refusal:
            rows = ()
        if target is None or target.formula or not rows:
            found.append([])
            continue
        to_change = rows_not_holding(target, as_written(edit, target), rows)
        found.append(_model_old_problems(edit, target, catalog, to_change))
    return found


def _model_old_problems(
    edit: Edit, target: ColumnInfo, catalog: Catalog, to_change: list[int]
) -> list[str]:
    """`old` must be what the target holds in every targeted row that
    does not already hold `new`; otherwise the LLM read another line of
    the table. Rows that hold different values cannot share one `old`
    ("PbBr2 for all samples" over a column that counts up): there an
    `old` that is empty or one of those values passes; the preview says
    "various" for them."""
    wrong = rows_not_holding(target, edit.old or '', to_change)
    if not wrong:
        return []
    held = _values(target, to_change)
    if len(held) > 1 and (not edit.old or any(same_value(edit.old, v) for v in held)):
        return []
    claimed = 'empty' if not edit.old else repr(edit.old)
    return [
        f'{column_name(target)} holds {held_values(target, catalog, wrong)}, not {claimed}'
    ]


_EMPTY_SAID = re.compile(r'empty|blank|nothing|none|null', re.I)


def old_said_problems(
    edit: Edit, target: ColumnInfo, catalog: Catalog, to_change: list[int]
) -> list[str]:
    """The old value the user said ("from 2000 to 4000"), as the model read
    it, against the sheet: the model's `old` is the table's, so a wrong
    value the user remembers never reaches the check above."""
    if not edit.said_old or not edit.said_old.strip():
        return []
    said = edit.said_old.strip()
    if target.type in ('bool', 'date', 'yyyymmdd') or _EMPTY_SAID.fullmatch(said):
        # 'yes', '1st of January', 'empty': other spellings than the cells',
        # not compared yet
        return []
    number = value(said)
    # in the column's unit: '0.5 min' over [s] is 30; a bare '0.5' takes the
    # unit of `new` ("from 0.5 to 1 min")
    unit = number.unit if number else None
    unit = unit or (said_unit(edit) if number and converted(edit, target) else None)
    compared = said
    if unit and not (target.unit and same_unit(unit, target.unit)):
        amount = convert(number.value, unit, target.unit) if target.unit else None
        if amount is None:
            return []  # another quantity: U decides about `new`
        compared = str(amount)
    # TODO: check that `said_old` is in the user's words, as V does for
    # `new`; one the model made up should be a check too
    held = _by_row(target)
    wrong = [  # speech writes text in any case: 'ag' is Ag
        r
        for r in to_change
        if not same_value(compared, held.get(r))
        and compared.casefold() != _key(held.get(r)).casefold()
    ]
    if not wrong:
        return []
    return [
        f'{column_name(target)}: you said it was {said!r}; '
        f'it holds {held_values(target, catalog, wrong)}'
    ]


def rows_not_holding(column: ColumnInfo, text: str, rows) -> list[int]:
    held = _by_row(column)
    return [r for r in rows if not same_value(text, held.get(r))]


def _by_row(column: ColumnInfo) -> dict[int, object]:
    return {r: g.value for g in column.groups for r in g.rows}


def _key(v) -> str:
    """One key per value as the user reads it, the way `same_value`
    compares: a number by its amount (3000, 3000.0 and '3000' are one),
    TRUE/FALSE as words, text as written, empty as ''."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return ''
    if isinstance(v, bool):
        return 'TRUE' if v else 'FALSE'
    if isinstance(v, int | float):
        return format(Decimal(str(v)).normalize(), 'f')
    if isinstance(v, str):
        n = value(v) if any(ch.isdigit() for ch in v) else None
        return format(n.value.normalize(), 'f') if n is not None else v.strip()
    return cell_text(v)


def _values(column: ColumnInfo, rows: list[int]) -> list[object]:
    """The distinct values the rows hold (`_key`), in row order."""
    held = _by_row(column)
    seen: dict[str, object] = {}
    for r in sorted(rows):
        seen.setdefault(_key(held.get(r)), held.get(r))
    return list(seen.values())


def held_values(column: ColumnInfo, catalog: Catalog, rows: list[int]) -> str:
    """ "'3000' on samples 1–3 and empty on samples 4–5"; many values:
    "11 different values on samples 2–13, from 'PbBr3' on sample 2 to
    'PbBr13' on sample 13", the first and the last of the rows asked."""
    held = _by_row(column)
    by_key: dict[str, list[int]] = {}
    shown: dict[str, str] = {}
    for r in sorted(rows):
        k = _key(held.get(r))
        by_key.setdefault(k, []).append(r)
        shown.setdefault(k, 'empty' if k == '' else repr(cell_text(held.get(r))))
    if len(by_key) > _LISTED_VALUES:
        first, last = next(iter(by_key)), _key(held.get(max(rows)))
        return (
            f'{len(by_key)} different values on samples {catalog.names(sorted(rows))}, '
            f'from {shown[first]} on sample {catalog.names(by_key[first][:1])} '
            f'to {shown[last]} on sample {catalog.names(by_key[last][-1:])}'
        )
    return ' and '.join(
        f'{shown[k]} on samples {catalog.names(rs)}' for k, rs in by_key.items()
    )
