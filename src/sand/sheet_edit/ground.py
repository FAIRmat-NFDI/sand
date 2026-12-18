"""Code checks every proposal against the real sheet before anything is
written.

Structure: W the target is writable, R the rows exist and are found by
exact match, S the samples the user named are the ones used. Value: A
the anchor ("the volume of the DMSO") holds and points at the target, O
`old` is what the cell holds (or one of the values, when the rows
differ), V `new` is in the user's words, T it fits
the column's type, U its unit is the column's or converts to it. N rows that already hold
the value are reported, not written.

W, R, T and U refuse: past them the write is impossible or plainly wrong.
S, A, O and V compare the proposal with the words or with what the
sheet holds around it; a mismatch there may be the check's misreading,
and the write stays possible: it is a check, shown on the edit (and
counted on "confirm all", which takes it too). Where code finds
nothing to compare ("the usual speed" names no number) the edit passes
with a doubt and low confidence.

Each check is a module of `checks/`; here they run in order.
"""

from dataclasses import dataclass

from sand.sheet_edit.catalog import (
    Catalog,
    ColumnInfo,
)
from sand.sheet_edit.checks.anchor import anchor_problems
from sand.sheet_edit.checks.base import Refusal, column_name, same_value, samples_text
from sand.sheet_edit.checks.old_value import (
    old_problems,
    old_said_problems,
    rows_not_holding,
)
from sand.sheet_edit.checks.rows import resolve_rows
from sand.sheet_edit.checks.sample_words import sample_words_problems
from sand.sheet_edit.checks.typed import as_written, typed_value
from sand.sheet_edit.checks.value_words import value_problems
from sand.sheet_edit.edits import (
    Edit,
)


@dataclass(frozen=True)
class Grounded:
    """A proposal that passed: which rows to write, what to write, what to
    warn about, and what the user should confirm."""

    edit: Edit
    rows: tuple[int, ...]  # Excel rows to write, in sheet order
    value: object  # what is written: 4000, 'DMSO', True; None clears the cell
    unchanged: tuple[int, ...] = ()  # rows already holding `new`: reported, not written
    notes: tuple[str, ...] = ()  # warnings the user sees before confirming
    doubts: tuple[str, ...] = ()  # what code could not check in the words
    # what the word checks (S A O V) found against it: shown on the edit
    checks: tuple[str, ...] = ()

    @property
    def status(self) -> str:
        return 'noop' if not self.rows else 'ok'


@dataclass(frozen=True)
class Refused:
    """A proposal that failed a check; `reasons` is what the user reads."""

    edit: Edit
    reasons: tuple[str, ...]


def ground(
    edit: Edit, catalog: Catalog, old_read: tuple[str, ...] | None = None
) -> Grounded | Refused:
    """Check one proposal against the sheet: the target can be written
    (W), the rows exist (R), the samples the user named are the rows used
    (S), the anchor holds (A), `old` is what the cell holds (O), `new` is
    in the words (V), fits the column (T) and its unit (U); rows already
    holding the value are set aside (N). `old_read`: the model's `old`
    as checked on the sheet it was read on (`read_old`), for an answer
    applied to another sheet: there `old` is out of date."""
    target = catalog.column(edit.target)
    if target is None:
        return Refused(edit, (f'{edit.target} is not a column of this sheet',))
    if target.formula:  # W
        return Refused(edit, (_read_only(target, catalog),))

    try:
        rows, notes = resolve_rows(edit.rows, catalog)  # R
    except Refusal as why:
        return Refused(edit, (str(why),))

    checks, doubts = sample_words_problems(edit, catalog, rows)  # S
    anchor = None
    if edit.anchor is not None:  # A
        anchor = catalog.column(edit.anchor.column)
        found = anchor_problems(edit, target, anchor, catalog, rows)
        checks, doubts = checks + found[0], doubts + found[1]
    if old_read is None:  # O
        checks += old_problems(edit, target, catalog, rows)
    else:
        to_change = rows_not_holding(target, as_written(edit, target), rows)
        checks += old_read or old_said_problems(edit, target, catalog, to_change)
    found = value_problems(edit, target, anchor, catalog)  # V
    checks, doubts = checks + found[0], doubts + found[2]
    notes = (*notes, *found[1])
    new, problems = typed_value(edit, target)  # T, U
    if problems:
        return Refused(edit, (*problems, *checks))

    held = {r: g.value for g in target.groups for r in g.rows}  # N
    written = as_written(edit, target)
    unchanged = tuple(r for r in rows if same_value(written, held.get(r)))
    if unchanged:
        which = (
            samples_text(unchanged, catalog)
            if len(unchanged) < len(rows)
            else f'all {len(rows)} samples'
        )
        notes = (
            *notes,
            f'{column_name(target)}: {which} already {written or "empty"}, nothing to change',
        )
    return Grounded(
        edit,
        tuple(r for r in rows if r not in unchanged),
        new,
        unchanged,
        notes,
        tuple(doubts),
        tuple(checks),
    )


def _read_only(target: ColumnInfo, catalog: Catalog) -> str:
    """The message for a formula column, naming the columns to edit instead."""
    inputs = [catalog.column(i) for i in target.inputs or ()]
    names = ', '.join(c.column.header for c in inputs if c)
    hint = f' from {names}; edit {names} instead' if names else ''
    return f'{column_name(target)} is calculated by a formula{hint}'
