"""S: the samples the user named in their words are the rows used."""

import re
from dataclasses import dataclass
from decimal import Decimal

from sand.sheet_edit.catalog import (
    Catalog,
    SampleInfo,
    numbered,
)
from sand.sheet_edit.edits import (
    Edit,
    Range,
    Where,
)
from sand.sheet_edit.numbers import (
    RANGE_WORDS,
    numbers,
)

SAMPLE_WORD_RE = re.compile(r'\bsamples?(?=\d|\b)', re.IGNORECASE)  # also 'sample1'

_FOR_SUBBATCH_RE = re.compile(
    r'\bfor\s+(?:the\s+)?(?:whole\s+|entire\s+)?sub-?\s?batch\b', re.IGNORECASE
)

SUBBATCH_RE = re.compile(r'\bsub-?\s?batch(?:es)?:?\s+', re.IGNORECASE)

EXCEPT_RE = re.compile(
    r'\b(?:except|excluding|but not|without|apart from|other than)\b\s*(?:samples?\s+)?',
    re.IGNORECASE,
)

# "all samples", "every sample", "all of the samples", "the whole subbatch"
_ALL_RE = re.compile(
    r'\b(?:all|every|each)\b(?:\s+\w+){0,2}?\s+samples?\b|\b(?:whole|entire)\s+sub-?\s?batch',
    re.IGNORECASE,
)

# words that may sit between sample numbers in one list: "1, 3 and 7 to 9"
_LIST_WORDS = {'and', 'or', 'to', 'through', 'thru', 'till', 'until', '&', 'plus'}

_LIST_WORDS |= {'no', 'number', 'nr', '#'}  # "sample no. 3"


def sample_words_problems(
    edit: Edit, catalog: Catalog, rows: tuple[int, ...]
) -> tuple[list[str], list[str]]:
    """Compare the samples the user named with the rows the edit uses.
    Returns (problems, doubts): problems where the words contradict the
    rows, doubts where the words name nothing the code can read ("the
    first three samples"). 'all' and a condition are fine only when no
    sample or subbatch was named."""
    said = said_samples(edit.said, catalog)
    spec = edit.rows
    problems, doubts = [], []
    subbatches = {s.subbatch for s in catalog.samples}
    if unknown := [b for b in said.subbatches if b not in subbatches]:
        return [f'there is no subbatch {", ".join(unknown)}'], []
    if said.unknown:
        problems.append(f'there is no sample {", ".join(said.unknown)}')
    named = {s.row for s in said.samples}
    excluded = {s.row for s in said.excluded}
    if spec == 'all' or isinstance(spec, Where):
        how = 'all samples' if spec == 'all' else 'samples chosen by a value'
        return problems + _nothing_named_problems(said, catalog, how), []
    if spec.subbatch is not None:
        problems += _subbatch_problems(spec.subbatch, said.subbatches, doubts)
        # "samples 1 to 3 of subbatches 0 and 1" is one edit per subbatch
        in_subbatch = {s.row for s in catalog.samples if s.subbatch == spec.subbatch}
        named, excluded = named & in_subbatch, excluded & in_subbatch
    if not named and (said.all or _whole_subbatch(edit.said, said)):
        named = set(_scope(catalog, spec.subbatch, said.subbatches)) - excluded
    if hit := sorted(excluded & set(rows)):
        problems.append(
            f'you excluded samples {catalog.names(hit)}, but the edit includes them'
        )
    if extra := sorted(named - set(rows)):
        problems.append(
            f'you named samples {catalog.names(extra)}, which the edit does not include'
        )
    if missing := sorted(set(rows) - named):
        if named:  # the user listed samples; the edit adds others
            problems.append(
                f'the edit includes samples {catalog.names(missing)}, which you did not name'
            )
        elif isinstance(spec, Range):
            doubts.append(
                f'samples {spec.first} to {spec.last}: not named in your words'
            )
        else:
            doubts.append(f'samples {catalog.names(missing)}: not named in your words')
    return problems, doubts


def _whole_subbatch(text: str, said: 'Said') -> bool:
    """'for subbatch 1' and nothing else about samples: the whole subbatch.
    Any other words around it may pick a part code cannot read ("the first
    three of subbatch 1"), so they stay a doubt."""
    if not said.subbatches or said.samples or said.unknown or said.excluded:
        return False
    return bool(_FOR_SUBBATCH_RE.search(text)) and not SAMPLE_WORD_RE.search(text)


def _subbatch_problems(
    wanted: str, said: tuple[str, ...], doubts: list[str]
) -> list[str]:
    """The edit's subbatch against the words: another one named is a
    contradiction, none named a doubt."""
    if wanted in said:
        return []
    if said:
        return [f'you named subbatch {", ".join(said)}, not {wanted}']
    doubts.append(f'subbatch {wanted}: not named in your words')
    return []


def _nothing_named_problems(said: 'Said', catalog: Catalog, how: str) -> list[str]:
    """'all' and a condition cover rows the user did not pick one by one,
    so naming samples, exclusions or a subbatch contradicts them."""
    problems = []
    if said.samples:
        rows = [s.row for s in said.samples]
        problems.append(
            f'you named samples {catalog.names(rows)}, but the edit would apply to {how}'
        )
    if said.excluded:
        rows = [s.row for s in said.excluded]
        problems.append(
            f'you excluded samples {catalog.names(rows)}, but the edit would apply to {how}'
        )
    if said.subbatches and len({s.subbatch for s in catalog.samples}) > 1:
        problems.append(
            f'you named subbatch {", ".join(said.subbatches)}, '
            f'but the edit would apply to {how} of every subbatch'
        )
    return problems


def _scope(catalog: Catalog, subbatch: str | None, said: tuple[str, ...]) -> list[int]:
    """The rows 'all samples' means: of the edit's subbatch, else of the
    subbatches the words name, else the whole sheet."""
    wanted = {subbatch} if subbatch is not None else set(said)
    return [s.row for s in catalog.samples if not wanted or s.subbatch in wanted]


@dataclass(frozen=True)
class Said:
    """What the user's words name."""

    samples: tuple[SampleInfo, ...]  # named, in sheet order, minus the excluded
    excluded: tuple[SampleInfo, ...]  # "except 3"
    unknown: tuple[str, ...]  # numbers after 'sample(s)' that no sample carries
    subbatches: tuple[str, ...]  # "of subbatch 1", "subbatches 0 and 1"
    all: bool  # "all samples", "the whole subbatch"


def said_samples(said: str, catalog: Catalog) -> Said:
    """Find the samples the user named in their words: what is listed right
    after 'sample(s)' ("samples 1, 3 and 7 to 9", "samples s_1 to s_3";
    ranges expanded in sheet order), and labels or Nomad IDs written out
    anywhere ('s_7', 'KIT_Synth_1'). A number names the sample with that
    number: '7' is sample '7', '07' or 's_7'. A subbatch in the words ('of
    subbatch 1') limits where names are looked up; without one, a name
    found in several subbatches names all of them."""
    subbatches = _said_subbatches(said)
    ordered = [s for s in catalog.samples if not subbatches or s.subbatch in subbatches]
    found, unknown = _after(SAMPLE_WORD_RE, said, ordered)
    excluded, unknown_excluded = _after(EXCEPT_RE, said, ordered)
    pattern = _literal_re(ordered)  # 's_7', 'ref' or a Nomad ID written out
    for m in pattern.finditer(said) if pattern else ():
        for s in _by_literal(ordered, m.group()):
            found[s.row] = s
    return Said(
        samples=tuple(found[r] for r in sorted(found) if r not in excluded),
        excluded=tuple(excluded[r] for r in sorted(excluded)),
        unknown=tuple(dict.fromkeys(unknown + unknown_excluded)),
        subbatches=subbatches,
        all=bool(_ALL_RE.search(said)),
    )


def _after(
    pattern: re.Pattern, said: str, ordered: list[SampleInfo]
) -> tuple[dict[int, SampleInfo], list[str]]:
    """Samples listed after each match of `pattern` ('samples', 'except'),
    by row, and the listed names no sample carries."""
    found: dict[int, SampleInfo] = {}
    unknown: list[str] = []
    for word in pattern.finditer(said):
        clause = sample_clause(said[word.end() :], ordered)
        for item in listed_samples(clause, ordered):
            for s in item.hits:
                found[s.row] = s
            if not item.hits:
                unknown.append(item.text)
    return found, unknown


@dataclass(frozen=True)
class _Item:
    """One thing listed after 'samples' - a number or a label - and the
    samples it names (none when the sheet has no such sample)."""

    start: int
    end: int
    text: str
    hits: tuple[SampleInfo, ...]


def listed_samples(clause: str, ordered: list[SampleInfo]) -> list[_Item]:
    """The items after 'samples' with ranges expanded: "1, 3 and 7 to 9"
    -> 1, 3, 7, 8, 9. A number after a range word that is no sample is a
    value ("samples 1 and 2 to 3000", "samples 1 to 3 to 3000"), not an
    unknown sample."""
    items = _items(clause, ordered)
    linked = [False] + [
        clause[a.end : b.start].strip().lower() in RANGE_WORDS
        for a, b in zip(items, items[1:])
    ]
    out = []
    i = 0
    while i < len(items):
        item = items[i]
        after = items[i + 1] if i + 1 < len(items) else None
        if after and linked[i + 1] and (span := _between(item, after, ordered)):
            out.append(
                _Item(item.start, after.end, clause[item.start : after.end], span)
            )
            i += 2
            continue
        if not (linked[i] and not item.hits):
            out.append(item)
        i += 1
    return out


def _between(a: _Item, b: _Item, ordered: list[SampleInfo]) -> tuple[SampleInfo, ...]:
    """The samples from a to b in sheet order. On a sheet where every label
    is one sample, a range spans subbatches ("1 to 9" over subbatches 1–8
    and 9–15); labels repeated per subbatch are followed within each subbatch where both are
    exactly one sample ("samples 1 to 3 of subbatches 0 and 1"). Empty
    when the range cannot be followed (backwards, or an end is no
    sample)."""
    unique = len({s.label for s in ordered}) == len(ordered)
    if unique and len(a.hits) == 1 and len(b.hits) == 1:
        lo, hi = ordered.index(a.hits[0]), ordered.index(b.hits[0])
        return tuple(ordered[lo : hi + 1])
    rows = []
    for subbatch in dict.fromkeys(s.subbatch for s in a.hits):
        first = [s for s in a.hits if s.subbatch == subbatch]
        last = [s for s in b.hits if s.subbatch == subbatch]
        if len(first) != 1 or len(last) != 1:
            continue
        lo, hi = ordered.index(first[0]), ordered.index(last[0])
        rows += [s for s in ordered[lo : hi + 1] if s.subbatch == subbatch]
    return tuple(rows)


def _items(clause: str, ordered: list[SampleInfo]) -> list[_Item]:
    """Numbers and labels in the clause, in order, each with the samples it
    names."""
    labels = {s.label for s in ordered if s.label}
    items = []
    for m in re.finditer(r'\S+', clause):
        token = m.group().strip('.,;:')
        hits = _by_literal(ordered, token)
        if hits or _prefixed(token, labels):
            start = m.start() + m.group().index(token)
            items.append(_Item(start, start + len(token), token, hits))
    for n in numbers(clause):
        if n.unit is not None or n.value != n.value.to_integral_value():
            continue
        if any(i.start <= n.start and n.end <= i.end for i in items):
            continue  # the 1 in 'A-1'
        items.append(_Item(n.start, n.end, n.text, _by_number(ordered, n.value)))
    return sorted(items, key=lambda i: i.start)


def _by_number(ordered: list[SampleInfo], number: Decimal) -> tuple[SampleInfo, ...]:
    """The samples a bare number names: label '7', '07' or 's_7' for 7."""
    hits = []
    for s in ordered:
        if not s.label:
            continue
        if s.label.isdigit():
            same = Decimal(s.label) == number
        else:
            parts = numbered(s.label)
            same = parts is not None and parts[1] == number
        if same:
            hits.append(s)
    return tuple(hits)


def _by_literal(ordered: list[SampleInfo], text: str) -> tuple[SampleInfo, ...]:
    """Samples whose label or Nomad ID is `text`; the exact spelling wins,
    else any spelling ('a' names 'A' unless there is also an 'a')."""
    if not text:
        return ()
    exact = tuple(s for s in ordered if text in (s.label, s.nomad_id))
    if exact:
        return exact
    low = text.lower()
    return tuple(
        s
        for s in ordered
        if low in {(s.label or '').lower(), (s.nomad_id or '').lower()}
    )


def _literal_re(ordered: list[SampleInfo]) -> re.Pattern | None:
    """Matches a non-numeric label or Nomad ID written as it is, anywhere
    in the words; longest first so 'Ctrl-2' is not read as 'Ctrl'. Exact
    spelling only, and no one-letter labels: 'a sample' is not sample A."""
    words = {
        w
        for s in ordered
        for w in (s.label, s.nomad_id)
        if w and len(w) > 1 and not w.isdigit()
    }
    if not words:
        return None
    longest_first = sorted(words, key=len, reverse=True)
    pattern = '|'.join(map(re.escape, longest_first))
    return re.compile(rf'(?<!\w)(?:{pattern})(?!\w)')


def _prefixed(token: str, labels: set[str]) -> bool:
    """Whether a token is shaped like the sheet's labels ('s_6' among
    's_1'..'s_13'), so a label that does not exist is still noticed."""
    parts = numbered(token)
    if parts is None or not parts[0]:
        return False
    return any((p := numbered(label)) and p[0] == parts[0] for label in labels)


def _said_subbatches(text: str) -> tuple[str, ...]:
    """'of subbatch 1' -> ('1',); 'subbatches 0 and 1' -> ('0', '1')."""
    out = []
    for m in SUBBATCH_RE.finditer(text):
        for i, w in enumerate(re.finditer(r'\S+', text[m.end() :])):
            word = re.sub(r"'s$", '', w.group().strip('.,;:'))
            joiner = word.lower() in _LIST_WORDS or re.fullmatch(r'[-–—,&]+', word)
            if i and not (joiner or numbers(word)):
                break
            if word and not joiner:
                out.append(word)
    return tuple(dict.fromkeys(out))


def sample_clause(text: str, ordered: list[SampleInfo]) -> str:
    """Cut the list right after 'samples': "1, 3 and 7 to 9 at 3000 rpm"
    -> "1, 3 and 7 to 9". Stops at the first word that is not a number,
    a label, a dash or a list word, and before a number with a unit."""
    labels = {s.label for s in ordered if s.label}
    pos = 0
    for m in re.finditer(r'\S+', text):
        word = m.group().strip('.,;:')
        is_number = bool(numbers(word)) or bool(
            re.fullmatch(r'[\d.,]+[-–—]?[\d.,]*', word)
        )
        if is_number and _has_unit(text[m.start() :]):
            break  # "samples 1 to 3 4000 rpm": the value ends the list
        if not (
            is_number
            or _by_literal(ordered, word)
            or _prefixed(word, labels)
            or word.lower() in _LIST_WORDS
            or not word  # "samples: 1", "1 , 3"
        ):
            break
        pos = m.end()
        if word and m.group().endswith(':'):
            break  # "samples 1 to 3: 4000"
    return text[:pos]


def _has_unit(text: str) -> bool:
    """Whether the number the text starts with carries a unit ('20 min')."""
    first = next(iter(numbers(text)), None)
    return first is not None and first.start == 0 and first.unit is not None
