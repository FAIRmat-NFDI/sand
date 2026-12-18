"""A: the anchor ("the volume of the DMSO") holds and points at the
target."""

from sand.sheet_edit.catalog import (
    Catalog,
    ColumnInfo,
)
from sand.sheet_edit.checks.base import column_name
from sand.sheet_edit.checks.old_value import held_values, rows_not_holding
from sand.sheet_edit.checks.value_words import in_words
from sand.sheet_edit.edits import (
    Edit,
)


def anchor_problems(
    edit: Edit,
    target: ColumnInfo,
    anchor: ColumnInfo | None,
    catalog: Catalog,
    rows: tuple[int, ...],
) -> tuple[list[str], list[str]]:
    """ "The volume of the DMSO": the anchor column must hold DMSO in the
    targeted rows and sit in the target's step; a numbered anchor
    (Solvent 2 name) reaches only its own number (Solvent 2 volume).
    Returns (problems, doubts). An anchor value not in the words is a
    problem, shown on the edit: the model may have put the value the
    table holds for the one the user said ("the volume of the DMF" read
    as the Ethanol's), and the edit then points at a step never named."""
    assert edit.anchor is not None
    if anchor is None:
        return [f'{edit.anchor.column} is not a column of this sheet'], []
    problems = []
    if anchor.column.section != target.column.section:
        problems.append(
            f'{column_name(anchor)} is not in the step of {column_name(target)}'
        )
    elif (
        anchor.family is not None
        and target.family is not None
        and anchor.family.index != target.family.index
    ):
        problems.append(
            f'{anchor.column.header} is number {anchor.family.index}, '
            f'{target.column.header} is number {target.family.index}'
        )
    wrong = rows_not_holding(anchor, edit.anchor.equals, rows)
    if wrong:
        problems.append(
            f'{column_name(anchor)} holds {held_values(anchor, catalog, wrong)}, '
            f'not {edit.anchor.equals!r}'
        )
    if not in_words(edit.anchor.equals, edit.said):
        problems.append(
            f'{column_name(anchor)}: you did not say {edit.anchor.equals!r}'
        )
    return problems, []
