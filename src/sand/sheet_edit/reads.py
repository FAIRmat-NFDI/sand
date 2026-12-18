"""Where an answer looked in the sheet: the values the note names and
the cells holding them. An answer read on one sheet holds on another
while these are the same there; the model is then not asked again.

Named values: the anchor, `where` and `said_old` values of the edits,
an `old` the user said, every text value of the sheet found in the
words ('20min' too), and the numbers of the words that are not an
edit's new value (the 120 of "the anneal at 120 °C"). They are looked
for in every column: "the DMSO" read while one column holds DMSO is
ambiguous once a second does. Which cells of the edits' rows are empty,
in the target and in the other numbered columns of its step, must stay
the same: the model may have picked a column for being empty ("add
DMSO as another solvent") or its sibling for being empty ("the solvent
time" while only Solvent 1 is filled).

Some answers hold only on the sheet they were read on (`whole`): a part
the model could not place or left out, a new value not in the words
(computed or copied from other cells), an anchor value not in the words.
"""

import json
import re
from dataclasses import dataclass

from sand.sheet_edit.catalog import Catalog, ColumnInfo
from sand.sheet_edit.checks.base import Refusal, same_value
from sand.sheet_edit.checks.rows import resolve_rows
from sand.sheet_edit.checks.typed import typed_value
from sand.sheet_edit.checks.value_words import (
    in_words,
    value_numbers,
    value_problems,
    word_pattern,
)
from sand.sheet_edit.coverage import coverage, sheet_values
from sand.sheet_edit.edits import ProposedEdits, Where
from sand.sheet_edit.numbers import value
from sand.sheet_edit.workbook import sha256

Cell = tuple[str, int]  # (column id, row)
_MIN_LENGTH = 2  # 'A' is a letter, not the value A


@dataclass(frozen=True)
class Reads:
    whole: str | None  # set: holds only on the sheet with this hash
    structure: str  # hash of the columns and the samples
    held: tuple[tuple[str, tuple[Cell, ...]], ...]  # named value -> its cells
    blank: tuple[tuple[str, tuple[int, ...]], ...]  # `where` empty: column -> rows
    empty: tuple[Cell, ...]  # cells the edits write that are empty


def reads_of(
    text: str, proposal: ProposedEdits, catalog: Catalog, sheet_hash: str
) -> Reads:
    if _whole(text, proposal, catalog):
        return Reads(sheet_hash, '', (), (), ())
    return _seen(text, proposal, catalog)


def holds(reads: Reads, text: str, proposal: ProposedEdits, catalog: Catalog) -> bool:
    """On another sheet: a `whole` answer never does."""
    return reads.whole is None and reads == _seen(text, proposal, catalog)


def to_json(reads: Reads) -> dict:
    return {
        'whole': reads.whole,
        'structure': reads.structure,
        'held': {name: [list(c) for c in cells] for name, cells in reads.held},
        'blank': {column: list(rows) for column, rows in reads.blank},
        'empty': [list(c) for c in reads.empty],
    }


def from_json(data) -> Reads | None:
    """None for anything malformed: the cache drops the answer."""
    try:
        whole, structure = data['whole'], data['structure']
        if not (whole is None or isinstance(whole, str)) or not isinstance(
            structure, str
        ):
            return None
        held = tuple(
            (name, tuple(_cell(c) for c in cells))
            for name, cells in sorted(data['held'].items())
        )
        blank = tuple(
            (column, tuple(_row(r) for r in rows))
            for column, rows in sorted(data['blank'].items())
        )
        empty = tuple(_cell(c) for c in data['empty'])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if not all(isinstance(n, str) for n, _ in held) or not all(
        isinstance(c, str) for c, _ in blank
    ):
        return None
    return Reads(whole, structure, held, blank, empty)


def _cell(c) -> Cell:
    column, row = c
    if not isinstance(column, str):
        raise TypeError
    return column, _row(row)


def _row(r) -> int:
    if not isinstance(r, int) or isinstance(r, bool):
        raise TypeError
    return r


def _whole(text: str, proposal: ProposedEdits, catalog: Catalog) -> bool:
    if proposal.unresolved or not coverage(text, proposal, catalog).complete:
        return True
    for edit in proposal.edits:
        target = catalog.column(edit.target)
        anchor = catalog.column(edit.anchor.column) if edit.anchor else None
        if target is None or (edit.anchor and anchor is None):
            return True
        if edit.anchor and not in_words(edit.anchor.equals, edit.said):
            return True
        problems, _, doubts = value_problems(edit, target, anchor, catalog)
        # a value the column cannot hold stands for a reading the passes
        # did not agree on (resolve._disputes): asked again elsewhere, as an
        # empty column takes "fast" as text
        if problems or doubts or typed_value(edit, target)[1]:
            return True
    return False


def _seen(text: str, proposal: ProposedEdits, catalog: Catalog) -> Reads:
    names = _names(text, proposal, catalog)
    held = tuple(
        (
            name,
            tuple(
                (column.id, row)
                for column in catalog.columns
                for group in column.groups
                if same_value(name, group.value)
                for row in sorted(group.rows)
            ),
        )
        for name in sorted(names)
    )
    blank = {}
    empty = []
    for edit in proposal.edits:
        if isinstance(edit.rows, Where) and edit.rows.equals is None:
            column = catalog.column(edit.rows.where)
            if column is not None:
                blank[column.id] = tuple(
                    sorted(r for g in column.groups if g.value is None for r in g.rows)
                )
        target = catalog.column(edit.target)
        try:
            rows, _ = resolve_rows(edit.rows, catalog)
        except Refusal:
            rows = ()
        for column in _picked_among(target, catalog):
            held_by = {r: g.value for g in column.groups for r in g.rows}
            empty += [(column.id, r) for r in rows if same_value('', held_by.get(r))]
    return Reads(
        None,
        _structure(catalog),
        held,
        tuple(sorted(blank.items())),
        tuple(sorted(set(empty))),
    )


def _picked_among(target: ColumnInfo | None, catalog: Catalog) -> list[ColumnInfo]:
    """The target and the other numbered columns of its step: "the
    solvent time" is Time 1 while only Solvent 1 is filled, and may be
    either once Solvent 2 is."""
    if target is None:
        return []
    if target.family is None:
        return [target]
    return [
        c
        for c in catalog.columns
        if c is target
        or (
            c.family is not None
            and c.column.section == target.column.section
            and c.family.group == target.family.group
            and c.family.index != target.family.index
        )
    ]


def _texts_in(text: str, catalog: Catalog) -> dict[str, re.Pattern]:
    """The text cells whose value is in `text`, number-like ones too
    ('20min': the coverage check leaves those to its number check)."""
    texts = {
        group.value.strip()
        for column in catalog.columns
        for group in column.groups
        if isinstance(group.value, str) and len(group.value.strip()) >= _MIN_LENGTH
    }
    patterns = {t: word_pattern(t) for t in texts}
    return {t: p for t, p in patterns.items() if p is not None and p.search(text)}


def _names(text: str, proposal: ProposedEdits, catalog: Catalog) -> set[str]:
    patterns = {**_texts_in(text, catalog), **sheet_values(catalog)}
    names = {t for t, p in patterns.items() if p.search(text)}
    news = {n.value for e in proposal.edits if (n := value(e.new)) is not None}
    for edit in proposal.edits:
        names |= {edit.anchor.equals} if edit.anchor else set()
        if isinstance(edit.rows, Where) and edit.rows.equals is not None:
            names.add(edit.rows.equals)
        if edit.said_old and edit.said_old.strip():
            names.add(edit.said_old.strip())
        # the value the model read, when the user said it ("the 20min ones")
        if edit.old and in_words(edit.old, edit.said):
            names.add(edit.old.strip())
        target = catalog.column(edit.target)
        if target is None:
            continue
        anchor = catalog.column(edit.anchor.column) if edit.anchor else None
        # a number inside a text value ('20min') is that value's
        inside = [m.span() for p in patterns.values() for m in p.finditer(edit.said)]
        names |= {
            format(n.value.normalize(), 'f')
            for n in value_numbers(edit.said, target, anchor, catalog)
            if n.value not in news
            and not any(s <= n.start and n.end <= e for s, e in inside)
        }
    return {n for n in names if n.strip()}


def _structure(catalog: Catalog) -> str:
    return sha256(
        json.dumps(
            [
                [
                    [c.id, c.column.section.label, c.column.header, c.formula]
                    + [list(c.inputs) if c.inputs is not None else None]
                    for c in catalog.columns
                ],
                [[s.row, s.label, s.subbatch] for s in catalog.samples],
            ]
        ).encode()
    )
