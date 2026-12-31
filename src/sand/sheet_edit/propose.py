"""From the reader's proposals to the pipeline's edits.

The reader (services/assistant_reader.py) names a step, a column and a
value in words; here each one is tied to the sheet: the column's id in
that step, the rows from the samples named, the anchor's cell found. A
proposal that fits no cell is unresolved, never guessed. Ground, preview
and apply then run as for any edit.
"""

import re
from dataclasses import dataclass

from sand.sheet_edit.catalog import Catalog, ColumnInfo
from sand.sheet_edit.checks.base import Refusal, same_value
from sand.sheet_edit.checks.rows import resolve_rows
from sand.sheet_edit.edits import (
    Ambiguous,
    Anchor,
    Edit,
    NotFound,
    ProposedEdits,
    Range,
    RowSpec,
    Samples,
    Unresolved,
    Unsure,
    Where,
)
from sand.sheet_edit.render import EMPTY, value_text

# a cached proposal depends on the reader's prompt and this mapping: the
# worker's cache version is both (activities.cache_version)
PROPOSE_VERSION = (
    'propose-2'  # 2: a named value matches an earlier edit whatever its case
)

INFO_STEP = 'info'  # the Experiment Info in a proposal, as the reader names it
SHOWN_GROUPS = 4  # values per sample shown in the outline before "varies"

_UNIT = re.compile(r'\s*\[[^\]]*\]')
_ISO = {'(empty)', 'null', 'none', ''}


def known_step(label: str, catalog: Catalog) -> str:
    """The label when it is one of the sheet's steps as the table names
    them ("2: Spin Coating"), else '': a note's label is free text, and
    only the lab view sets it to the step on the screen."""
    return label if label in {c.column.section.label for c in catalog.columns} else ''


def shown_position(step: str, catalog: Catalog) -> int | None:
    """The reader's "step on the screen" for a note's step label: its
    position, 0 for the Experiment Info, None when the label is none of
    the sheet's."""
    for c in catalog.columns:
        if c.column.section.label == step:
            return c.column.section.position or 0
    return None


def outline(catalog: Catalog) -> list[dict]:
    """The sheet as the reader takes it, with values: per column "name =
    value", the values per sample when they differ, "(formula)" for a
    computed column."""
    steps: dict[str, dict] = {}
    for c in catalog.columns:
        section = c.column.section
        step = steps.setdefault(
            section.label,
            {
                'position': section.position or 0,
                'title': section.step_type,
                'sub': [],
                'columns': [],
            },
        )
        step['columns'].append(f'{c.column.header} = {_shown(c, catalog)}')
    return list(steps.values())


def _shown(column: ColumnInfo, catalog: Catalog) -> str:
    if column.formula:
        return '(formula)'
    groups = [g for g in column.groups if g.rows]
    if len(groups) <= 1:
        return value_text(groups[0].value) if groups else EMPTY
    if len(groups) > SHOWN_GROUPS:
        return f'varies: {len(groups)} values'
    return ' / '.join(
        f'{value_text(g.value)} (samples {catalog.names(g.rows)})' for g in groups
    )


@dataclass(frozen=True)
class _Step:
    label: str
    columns: tuple[ColumnInfo, ...]


def proposed(answer: dict, catalog: Catalog) -> ProposedEdits:
    """The reader's checked answer as edits and unresolved items. The
    proposals are tied in order: an anchor may be a value an earlier
    proposal of the same note sets."""
    edits: list[Edit] = []
    unresolved: list[Unresolved] = []
    for raw in answer.get('proposals', []):
        made = _edit(raw, catalog, edits)
        (edits if isinstance(made, Edit) else unresolved).append(made)
    unresolved += [
        Unsure(reason='unsure', said=u['from'], why=u.get('why', ''))
        for u in answer.get('unsure', [])
    ]
    return ProposedEdits(edits=edits, unresolved=unresolved)


def _edit(raw: dict, catalog: Catalog, before: list[Edit]) -> Edit | Unresolved:
    said = raw['from']
    step = _section(raw['step'], catalog)
    if step is None:
        return NotFound(reason='not_found', said=said)
    target = _column(raw['column'], step)
    if target is None:
        return NotFound(reason='not_found', said=said)
    try:
        rows = _rows(raw.get('samples'), catalog, step)
    except Refusal:
        return NotFound(reason='not_found', said=said)
    anchor = None
    if raw.get('anchor'):
        found = _anchored(target, raw['anchor'], step, rows, catalog, before)
        if not isinstance(found, tuple):
            return found.model_copy(update={'said': said})
        target, anchor = found
    return Edit(
        target=target.id,
        rows=rows,
        anchor=anchor,
        old=_old(raw.get('old')),
        said_old=raw.get('said_old'),
        new=raw['value'],
        unit=raw.get('unit'),
        said=said,
    )


def _old(old: str | None) -> str | None:
    """The sheet's value as the reader copied it; none when the outline
    showed none, or showed several (the model copies that line too)."""
    if old is None or old.strip().casefold() in _ISO:
        return None
    if ' (samples ' in old or old.startswith('varies:'):
        return None
    return old


def _section(step: object, catalog: Catalog) -> _Step | None:
    """The step a proposal names: 'info' is the Experiment Info, N the
    step at position N."""
    position = None if step == INFO_STEP else step
    columns = [c for c in catalog.columns if c.column.section.position == position]
    return _Step(columns[0].column.section.label, tuple(columns)) if columns else None


def _plain(header: str) -> str:
    return ' '.join(_UNIT.sub('', header).split()).casefold()


def _column(name: str, step: _Step) -> ColumnInfo | None:
    """The column of the step the reader names, its unit left out or not."""
    wanted = name.strip().casefold()
    for c in step.columns:
        if c.column.header.strip().casefold() == wanted:
            return c
    plain = _plain(name)
    hits = [c for c in step.columns if _plain(c.column.header) == plain]
    return hits[0] if len(hits) == 1 else None


def _rows(samples: dict | None, catalog: Catalog, step: _Step) -> RowSpec:
    """The reader's samples as a row spec. One range stays a range; a
    mix of forms is spelled out as labels, each range expanded by the
    rows check (sheet order), as a range alone would be."""
    if not samples:
        return 'all'
    subbatch = samples.get('subbatch')
    if subbatch is not None and subbatch not in {s.subbatch for s in catalog.samples}:
        raise Refusal(f'no subbatch {subbatch}')
    keys = set(samples) - {'all', 'subbatch'}
    if keys == {'where'}:
        if subbatch is not None:
            raise Refusal('samples named by a value and a subbatch at once')
        return _where(samples['where'], catalog, step)
    if keys == {'ranges'} and len(samples['ranges']) == 1 and not samples.get('all'):
        first, last = samples['ranges'][0]
        return Range(first=str(first), last=str(last), subbatch=subbatch)
    # within the subbatch named, when one is: "all of batch B" is its samples
    in_scope = [
        s for s in catalog.samples if subbatch is None or s.subbatch == subbatch
    ]
    labels = [s.label for s in in_scope if s.label]
    if subbatch is None and (samples.get('all') or not keys):
        return 'all'
    chosen: list[str] = [str(n) for n in samples.get('numbers', [])]
    if samples.get('all') or not keys:
        chosen += labels
    for first, last in samples.get('ranges', []):
        spec = Range(first=str(first), last=str(last), subbatch=subbatch)
        rows, _ = resolve_rows(spec, catalog)
        chosen += [s.label for s in in_scope if s.row in rows]
    if samples.get('first'):
        chosen += labels[: samples['first']]
    if samples.get('last'):
        chosen += labels[-samples['last'] :]
    if 'where' in samples:
        raise Refusal('samples named by a value and by number at once')
    if not chosen:
        raise Refusal('no samples')
    return Samples(samples=list(dict.fromkeys(chosen)), subbatch=subbatch)


def _where(where: dict, catalog: Catalog, step: _Step) -> Where:
    """A group named by a value: the column is in the step named with
    it, else in the proposal's step."""
    holder = step
    if 'step' in where:
        holder = _section(where['step'], catalog)
        if holder is None:
            raise Refusal(f'no step {where["step"]}')
    column = _column(where['column'], holder)
    if column is None:
        raise Refusal(f'no column {where["column"]}')
    return Where(where=column.id, equals=where['value'])


def _anchored(  # noqa: PLR0913, PLR0917
    target: ColumnInfo,
    anchor: dict,
    step: _Step,
    rows: RowSpec,
    catalog: Catalog,
    before: list[Edit],
) -> tuple[ColumnInfo, Anchor | None] | Unresolved:
    """ "The volume of the DMSO": the numbered column (Solvent n volume)
    whose anchor sibling (Solvent n name) holds the value, in the sheet
    or in an earlier proposal of the same note. One such number gives
    the target; several are ambiguous; none is not found. Without
    numbered columns the anchor is kept as said for the checks. An
    anchor column the step does not have is found by its value: the
    one column of the step that holds it (never dropped unchecked)."""
    value = anchor['value']
    try:
        written, _ = resolve_rows(rows, catalog)
    except Refusal:
        written = tuple(s.row for s in catalog.samples)
    named = _column(anchor.get('column', ''), step) if anchor.get('column') else None
    set_in_note = False
    if named is None:
        in_sheet = [c for c in step.columns if _holds(c, value, written)]
        in_note = [
            c for c in step.columns if _set_before(c, value, written, before, catalog)
        ]
        holders = list(dict.fromkeys(in_sheet + in_note))
        if not holders:
            return NotFound(reason='not_found', said='')
        if len(holders) > 1:
            return Ambiguous(
                reason='ambiguous', candidates=[c.id for c in holders], said=''
            )
        named = holders[0]
        set_in_note = named not in in_sheet
    if target.family is None or named.family is None:
        kept = None if set_in_note else Anchor(column=named.id, equals=value)
        return target, kept
    found: list[tuple[ColumnInfo, Anchor | None]] = []
    for candidate in _siblings(target, step):
        holder = _numbered_like(named, candidate.family.index, step)
        if holder is None:
            continue
        if _holds(holder, value, written):
            found.append((candidate, Anchor(column=holder.id, equals=value)))
        elif _set_before(holder, value, written, before, catalog):
            found.append((candidate, None))
    if len(found) == 1:
        return found[0]
    if found:
        return Ambiguous(
            reason='ambiguous', candidates=[c.id for c, _ in found], said=''
        )
    return NotFound(reason='not_found', said='')


def _set_before(
    column: ColumnInfo,
    value: str,
    rows: tuple[int, ...],
    before: list[Edit],
    catalog: Catalog,
) -> bool:
    """An earlier edit of the same note puts the value in this column, on
    every row the new edit writes: "solvent 2 is DMSO for sample 1" does
    not make sample 2's time "the time of the DMSO"."""
    for e in before:
        if e.target != column.id or not _same_said(value, e.new):
            continue
        try:
            covered, _ = resolve_rows(e.rows, catalog)
        except Refusal:
            continue
        if set(rows) <= set(covered):
            return True
    return False


def _field(column: ColumnInfo) -> str:
    """The header without the family's number: 'Solute 2 name' and
    'Solute 1 name' are 'solute name', 'Solute 1 type' is not."""
    assert column.family is not None
    number = rf'(?<!\d){column.family.index}(?!\d)'
    return ' '.join(re.sub(number, ' ', _plain(column.column.header)).split())


def _siblings(target: ColumnInfo, step: _Step) -> list[ColumnInfo]:
    return [
        c
        for c in step.columns
        if c.family is not None
        and c.family.group == target.family.group
        and _field(c) == _field(target)
    ]


def _numbered_like(anchor: ColumnInfo, index: int, step: _Step) -> ColumnInfo | None:
    return next(
        (
            c
            for c in step.columns
            if c.family is not None
            and c.family.index == index
            and c.family.group == anchor.family.group
            and _field(c) == _field(anchor)
        ),
        None,
    )


def _same_said(value: str, stored) -> bool:
    """A value named in speech: text whatever its case ("ethanol" names
    the cell 'Ethanol')."""
    if (
        isinstance(stored, str)
        and stored.strip().casefold() == value.strip().casefold()
    ):
        return True
    return same_value(value, stored)


def _holds(column: ColumnInfo, value: str, rows: tuple[int, ...]) -> bool:
    return any(
        _same_said(value, g.value) for g in column.groups if set(g.rows) & set(rows)
    )
