"""T, U: the new value fits the column's type, and its unit is the
column's or converts to it."""

from sand.sheet_edit.catalog import (
    ColumnInfo,
    is_day,
)
from sand.sheet_edit.checks.base import Refusal, column_name
from sand.sheet_edit.edits import (
    Edit,
)
from sand.sheet_edit.numbers import (
    convert,
    numbers,
    same_unit,
    value,
)
from sand.sheet_edit.render import EMPTY


def typed_value(edit: Edit, target: ColumnInfo) -> tuple[object, list[str]]:
    """`new` with its `unit` in the type the column holds, ready to write:
    4000 rpm into a [rpm] column is 4000, 2 min into a [s] column 120
    (converted only when the unit is not the column's); text stays text,
    its unit after it; '' clears. Returns (value, problems)."""
    try:
        return _typed(edit.new.strip(), said_unit(edit), target), []
    except Refusal as why:
        return None, [str(why)]


def said_unit(edit: Edit) -> str | None:
    return (edit.unit or '').strip() or None


def converted(edit: Edit, target: ColumnInfo) -> bool:
    """Whether the unit said is not the column's: 2 min into [s]."""
    unit = said_unit(edit)
    return bool(
        unit
        and target.unit
        and target.type != 'text'
        and not same_unit(unit, target.unit)
    )


def as_written(edit: Edit, target: ColumnInfo) -> str:
    """`new` as the cell will hold it, to compare with what cells hold: 2
    min into [s] is '120'."""
    written, problems = typed_value(edit, target)
    if problems or written is None or not said_unit(edit):
        return edit.new
    return str(written)


_EXACT_DIGITS = 15  # more: a conversion that does not end (100 s in min)


def _typed(new: str, unit: str | None, target: ColumnInfo) -> object:  # noqa: PLR0911, PLR0912
    name = column_name(target)
    if new == EMPTY:  # the LLM copied the table's marker for an empty cell
        raise Refusal(
            f'{name}: {new!r} is how the table shows an empty cell, not a value'
        )
    if new == '':
        return None
    if unit and target.type in ('bool', 'date', 'yyyymmdd'):
        raise Refusal(f'{name} takes no unit; you said {new} {unit}')
    if target.type == 'bool':
        if new.upper() not in ('TRUE', 'YES', 'FALSE', 'NO'):
            raise Refusal(f'{name} holds TRUE/FALSE; {new!r} is neither')
        return new.upper() in ('TRUE', 'YES')
    if target.type == 'date':
        raise Refusal(f'{name} holds dates; sand does not edit dates yet')
    if target.type == 'text':
        if unit and not (target.unit and same_unit(unit, target.unit)):
            return f'{new} {unit}'
        return new
    number = value(new)
    if number is None:
        if target.type == 'yyyymmdd':
            raise Refusal(f'{name} holds dates written as 20250101; {new!r} is not one')
        if target.type in ('int', 'float') or (target.unit and (unit or numbers(new))):
            # '500 r/min' or 'five hundred r/min' into an empty [rpm] column:
            # a number with words code cannot read, never written as text
            raise Refusal(f'{name} holds numbers; {new!r} is not a number')
        return f'{new} {unit}' if unit else new  # an empty or mixed column
    if number.unit is not None:
        # the unit belongs in `unit`; a value that still holds one is not read
        raise Refusal(f'{name}: {new!r} is not a plain number')
    amount = number.value
    if unit:
        if not target.unit:
            if target.type in ('int', 'float'):
                raise Refusal(f'{name} has no unit; you said {new} {unit}')
            return f'{new} {unit}'  # an empty or mixed column keeps what was said
        if not same_unit(unit, target.unit):
            amount = convert(amount, unit, target.unit)
            if amount is None:
                raise Refusal(f'{name} is in {target.unit}; {new} {unit} is not')
            if len(amount.as_tuple().digits) > _EXACT_DIGITS:
                raise Refusal(
                    f'{name} is in {target.unit}; {new} {unit} is not a number '
                    f'of {target.unit} that can be written exactly'
                )
    plain = int(amount) if amount == amount.to_integral_value() else float(amount)
    if target.type == 'yyyymmdd' and not (
        isinstance(plain, int) and is_day(str(plain))
    ):
        raise Refusal(f'{name} holds dates written as 20250101; {new!r} is not one')
    return plain
