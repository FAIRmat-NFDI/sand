"""V: `new` is in the user's words, with its unit."""

import re
from decimal import Decimal

from sand.sheet_edit.catalog import (
    Catalog,
    ColumnInfo,
    is_day,
)
from sand.sheet_edit.checks.base import column_name
from sand.sheet_edit.checks.sample_words import (
    EXCEPT_RE,
    SAMPLE_WORD_RE,
    SUBBATCH_RE,
    listed_samples,
    sample_clause,
)
from sand.sheet_edit.checks.typed import said_unit
from sand.sheet_edit.edits import (
    Edit,
)
from sand.sheet_edit.numbers import (
    Number,
    comparable,
    numbers,
    same_unit,
    value,
)

_STEP_WORDS = {'step', 'section'}  # words a step number follows

_CLEAR_WORDS = re.compile(r'\b(?:clear|empty|blank|delete|remove|erase|none)\b', re.I)

_TRUE_WORDS = re.compile(r'\b(?:true|yes|on|enabled?|checked)\b', re.I)

_FALSE_WORDS = re.compile(r'\b(?:false|no|off|disabled?|unchecked)\b', re.I)


def value_problems(
    edit: Edit, target: ColumnInfo, anchor: ColumnInfo | None, catalog: Catalog
) -> tuple[list[str], list[str], list[str]]:
    """`new` must come from the user's words. A number is compared with the
    numbers said that are values (not sample numbers, not the 2 of
    'solvent 2'); text is looked for as written. Returns (problems,
    notes, doubts): a problem when the words hold other numbers but not
    this one; a note when it was read from words ('four thousand'); a
    doubt when the words hold nothing to compare."""
    new, said = edit.new.strip(), edit.said
    where = f'{column_name(target)}: {new!r}'
    doubt = [f'{where} not found in your words']
    if new == '':
        return [], [], [] if _CLEAR_WORDS.search(said) else doubt
    if target.type == 'bool':
        words = _TRUE_WORDS if new.upper() in ('TRUE', 'YES') else _FALSE_WORDS
        return [], [], [] if words.search(said) else doubt
    number = None if target.type == 'text' else value(new)  # text: as written
    if number is None:
        return [], [], [] if in_words(new, said) else doubt
    candidates = value_numbers(said, target, anchor, catalog)
    if target.type == 'yyyymmdd':  # only a day written as 20250101 compares
        candidates = [c for c in candidates if is_day(str(c.value))]
    matches = [c for c in candidates if c.value == number.value]
    if matches:
        spoken = [m.text for m in matches if not any(ch.isdigit() for ch in m.text)]
        notes = (
            [f'{where}: read from {spoken[0]!r}'] if len(spoken) == len(matches) else []
        )
        unit = said_unit(edit)
        if unit and target.unit and same_unit(unit, target.unit):
            unit = None  # the column's unit: nothing to convert, as if none said
        return _unit_said(unit, matches, target, catalog, said), notes, []
    if candidates:
        said_numbers = ', '.join(c.text for c in candidates)
        return [f'{where} is not in your words; you said {said_numbers}'], [], []
    # nothing to compare: no number said, or a date said in words ('2nd of
    # February 2025'), which code does not read yet
    return [], [], doubt


def _unit_given(
    unit: str, matches: list[Number], target: ColumnInfo, said: str
) -> list[str]:
    """Every mention of the amount was said with `unit`: "rotation time 2
    °C and annealing time 2 min" does not tell which 2 is the edit's."""
    with_it = [m for m in matches if _carries(said, m, unit)]
    if len(with_it) == len(matches):
        return []
    if with_it:
        mentions = ', '.join(m.text for m in matches)
        return [
            f'{column_name(target)}: you said {mentions}; '
            f"not sure {unit!r} is this value's"
        ]
    return [f'{column_name(target)}: you did not say {unit!r} with the value']


def _carries(said: str, number: Number, unit: str) -> bool:
    """The number was said with `unit`: read with it, or written right
    after it in a form code does not read ('r/min')."""
    if number.unit:
        return same_unit(number.unit, unit)
    return _unit_follows(said, number, unit)


def _unit_follows(said: str, number: Number, unit: str) -> bool:
    """`unit` as written right after the number, or after the end of its
    range ('5 to 6 minutes'): never a unit said with another value."""
    chars = [re.escape(ch) for ch in unit if ch not in ' -']
    if not chars:
        return False
    pattern = (
        r'\s*(?:(?:to|-|–)\s*[\w.,]+\s*)?' + r'[\s-]*'.join(chars) + r'(?![A-Za-z0-9])'
    )
    return re.match(pattern, said[number.end :], re.IGNORECASE) is not None


def _unit_said(
    unit: str | None,
    matches: list[Number],
    target: ColumnInfo,
    catalog: Catalog,
    said: str,
) -> list[str]:
    """The edit's unit must be said with the value. With none, the unit
    said must be the column's: "rotation speed 500 rpm/s" answered 500
    and no unit for a [rpm] column (#165). Only units of the column's
    quantity or of another column of the sheet count: 'uh' and 'um' after
    a spoken number are words, not units."""
    if unit:
        return _unit_given(unit, matches, target, said)
    if not target.unit:
        return []
    if any(m.unit is None or same_unit(m.unit, target.unit) for m in matches):
        return []
    units = {c.unit for c in catalog.columns if c.unit}
    meant = [
        m
        for m in matches
        if comparable(m.unit, target.unit) or any(same_unit(m.unit, u) for u in units)
    ]
    if not meant:
        return []
    said = ', '.join(m.text for m in meant)
    return [f'{column_name(target)}: you said {said}, the column is in {target.unit}']


def value_numbers(
    said: str, target: ColumnInfo, anchor: ColumnInfo | None, catalog: Catalog
) -> list[Number]:
    """The numbers in the words that can be a value: not after 'samples'
    or 'subbatch', and not a number of the column's name next to one of
    its words (the 2 in 'solvent 2 volume', 'spin coating 2 speed' or
    'step 2'). Positions are in `said`."""
    blanked = said
    ordered = list(catalog.samples)
    for m in SUBBATCH_RE.finditer(said):  # subbatch names
        end = m.end() + len(sample_clause(said[m.end() :], ordered))
        blanked = _blank(blanked, m.end(), end)
    for pattern in (
        SAMPLE_WORD_RE,
        EXCEPT_RE,
    ):  # sample names, not a value after them
        for m in pattern.finditer(said):
            clause = sample_clause(said[m.end() :], ordered)
            for item in listed_samples(clause, ordered):
                if item.hits:
                    blanked = _blank(blanked, m.end() + item.start, m.end() + item.end)
    names = [target.column.header, target.column.section.label]
    if anchor:
        names += [anchor.column.header, anchor.column.section.label]
    words = {w.lower() for w in re.findall(r'[A-Za-z]{3,}', ' '.join(names))}
    words |= _STEP_WORDS  # 'step 2 set the speed to 4000'
    indexes = {Decimal(d) for d in re.findall(r'\d+', ' '.join(names))}
    out = []
    for n in numbers(blanked):
        before = re.findall(r'[A-Za-z]+', blanked[: n.start])
        after = re.findall(r'[A-Za-z]+', blanked[n.end :])
        neighbours = {w.lower() for w in before[-1:] + after[:1]}
        if n.unit is None and n.value in indexes and neighbours & words:
            continue  # a number with a unit is a value ('rate 2 angstrom per second')
        out.append(n)
    return out


def _blank(text: str, start: int, end: int) -> str:
    return text[:start] + ' ' * (end - start) + text[end:]


def in_words(text: str, said: str) -> bool:
    """Text as written, ignoring case, spaces and hyphens, as a whole word:
    'Me 4PACz' is 'Me-4PACz'; '15min' is '15 MIN' but not '15 minutes'."""
    pattern = word_pattern(text)
    return pattern is not None and pattern.search(said) is not None


def word_pattern(text: str) -> re.Pattern | None:
    """The pattern `in_words` matches with; None for text without
    characters ('', ' -')."""
    chars = [re.escape(ch) for ch in text if ch not in ' -']
    if not chars:
        return None
    pattern = r'(?<![A-Za-z0-9])' + r'[\s-]*'.join(chars) + r'(?![A-Za-z0-9])'
    return re.compile(pattern, re.IGNORECASE)
