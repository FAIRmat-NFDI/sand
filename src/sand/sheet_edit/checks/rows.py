"""R: the rows an edit names exist, found by exact match."""

from sand.sheet_edit.catalog import (
    Catalog,
    SampleInfo,
    sample_ranges,
)
from sand.sheet_edit.checks.base import (
    Refusal,
    RowsAndNotes,
    cell_text,
    column_name,
    same_value,
)
from sand.sheet_edit.edits import (
    Range,
    Samples,
    Where,
)

_SHOWN_VALUES = 8


def resolve_rows(spec, catalog: Catalog) -> RowsAndNotes:
    """Turn a row spec ('all', samples, a range, a condition) into Excel
    row numbers, plus notes to show (a gap in a range). Raises Refusal
    when a sample, subbatch or matching row does not exist."""
    samples = catalog.samples
    if not samples:
        raise Refusal('the sheet has no sample rows')
    if spec == 'all':
        return tuple(s.row for s in samples), ()
    if isinstance(spec, Samples):
        found = [
            sample_by_label(catalog, label, spec.subbatch)
            for label in dict.fromkeys(spec.samples)
        ]
        return tuple(sorted(s.row for s in found)), ()
    if isinstance(spec, Range):
        return _range_rows(catalog, spec)
    if isinstance(spec, Where):
        return _where_rows(catalog, spec)
    raise Refusal(f'unknown row form {spec!r}')


def sample_by_label(catalog: Catalog, label: str, subbatch: str | None) -> SampleInfo:
    """The sample called `label` - the name in the Sample column ('7',
    's_7'), not the Excel row. Refuses when there is none, or when the name
    is in several subbatches and no subbatch was given."""
    if subbatch is not None and subbatch not in {s.subbatch for s in catalog.samples}:
        raise Refusal(f'there is no subbatch {subbatch}')
    hits = [
        s
        for s in catalog.samples
        if s.label == label and (subbatch is None or s.subbatch == subbatch)
    ]
    if not hits:
        where = f' in subbatch {subbatch}' if subbatch is not None else ''
        raise Refusal(f'there is no sample {label}{where}')
    if len(hits) > 1:
        batches = ', '.join(str(s.subbatch) for s in hits)
        raise Refusal(f'sample {label} is in subbatches {batches}: say which one')
    return hits[0]


def _range_rows(catalog: Catalog, spec: Range) -> RowsAndNotes:
    """Rows from `first` to `last` as they stand in the sheet. A missing
    number in between (no sample 22) is a note, not an error."""
    first = sample_by_label(catalog, spec.first, spec.subbatch)
    last = sample_by_label(catalog, spec.last, spec.subbatch)
    # the range runs in sheet order, within the subbatch when one is named
    ordered = [
        s
        for s in catalog.samples
        if spec.subbatch is None or s.subbatch == spec.subbatch
    ]
    a, b = ordered.index(first), ordered.index(last)
    if a > b:
        raise Refusal(
            f'samples {spec.first} to {spec.last}: {spec.first} comes after {spec.last} in the sheet'
        )
    chosen = ordered[a : b + 1]
    notes = ()
    missing = _missing_between(spec.first, spec.last, [s.label for s in chosen])
    if missing:
        notes = (
            f'samples {spec.first} to {spec.last}: no sample {sample_ranges(missing)}, '
            f'applied to {len(chosen)} samples',
        )
    return tuple(s.row for s in chosen), notes


def _missing_between(first: str, last: str, present: list[str]) -> list[str]:
    """Numbers from first to last that no sample carries: 20, 25 with no 22
    -> ['22']. Only when both ends are plain numbers."""
    if not (first.isdigit() and last.isdigit()):
        return []
    have = set(present)
    return [str(n) for n in range(int(first), int(last) + 1) if str(n) not in have]


def _where_rows(catalog: Catalog, spec: Where) -> RowsAndNotes:
    """Rows where a column holds exactly `equals` (None: is empty). When no
    row matches, the refusal lists what the column does hold."""
    column = catalog.column(spec.where)
    if column is None:
        raise Refusal(f'{spec.where} is not a column of this sheet')
    rows = tuple(
        r
        for g in column.groups
        for r in g.rows
        if (g.value is None and spec.equals is None)
        or (spec.equals is not None and same_value(spec.equals, g.value))
    )
    if not rows:
        wanted = 'empty' if spec.equals is None else repr(spec.equals)
        shown = [repr(cell_text(g.value)) for g in column.groups[:_SHOWN_VALUES]]
        more = ', ...' if len(column.groups) > _SHOWN_VALUES else ''
        raise Refusal(
            f'no sample has {column_name(column)} = {wanted}; it holds {", ".join(shown)}{more}'
        )
    return tuple(sorted(rows)), ()
