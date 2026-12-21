"""Does NOMAD still hold what its parser makes of a batch sheet?

The lab's parser is run on the sheet in memory, and the entry files it
would write are compared with the ones in the sheet's upload. A field
edited in NOMAD's form, an entry left over from an earlier read of the
sheet, or one missing, shows up as a difference. Which side changed can't
be told, only that they differ.
"""

import contextlib
import importlib
import io
import json
import math
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from sand.services.nomad_api import read_raw_files

BATCH_PARSER_MODULE = 'nomad_perotf.parsers.perotf_batch_parser'

# the entries the batch parser makes; other files in the upload, e.g. the
# lab's measurements, are not the sheet's and are left out
_PACKAGE = 'nomad_perotf.schema_packages.perotf_package.'
BATCH_ENTRY_M_DEFS = frozenset(
    _PACKAGE + name
    for name in (
        'peroTF_ALD',
        'peroTF_Batch',
        'peroTF_Cleaning',
        'peroTF_CloseSpaceSublimation',
        'peroTF_DipCoating',
        'peroTF_Evaporation',
        'peroTF_InkjetPrinting',
        'peroTF_Lamination',
        'peroTF_Process',
        'peroTF_Sample',
        'peroTF_SlotDieCoating',
        'peroTF_SpinCoating',
        'peroTF_Sputtering',
        'peroTF_Substrate',
        'peroTF_ThermalAnnealing',
    )
)

ENTRY_SUFFIX = '.archive.json'
# the parser's files are at the upload's top level
ENTRY_FILES = r'^[^/]*\.archive\.json$'

# NOMAD's classic GUI saves an entry as processed: these fields come from
# NOMAD's normalizing, not from anyone, and are not listed when only NOMAD
# has them
DERIVED_FIELDS = frozenset(('name', 'm_def_id', 'datetime', 'method', 'layer_material'))
DERIVED_PREFIXES = ('jv_history_',)
_STEP_RE = re.compile(r'(\d+)_(\d+)_(.+)')
_SUBSTRATE_RE = re.compile(r'(\d+)_substrate')
_ITEM_RE = re.compile(r'(.+)\[(\d+)\]')


@dataclass(frozen=True)
class Difference:
    # 'differs': a field the sheet sets has another value in NOMAD (None:
    # not set there); 'only_in_nomad': set in NOMAD, not by the sheet;
    # 'entry_only_in_nomad', 'entry_missing', 'entry_unreadable': a whole
    # entry, with no field
    kind: str
    file: str  # '1_0_cleaning.archive.json'
    path: str  # 'cleaning[0].time'; '' for a whole entry
    entry: str  # for users: 'Step 1, cleaning'
    field: str  # for users: 'cleaning 1, time [s]'
    excel: object = None
    nomad: object = None


class _InMemory:
    """The archive context the parser writes its entry files through
    (`create_archive`): kept here, nothing reaches NOMAD."""

    def __init__(self) -> None:
        self.files: dict[str, dict] = {}

    def raw_path_exists(self, path: str) -> bool:
        return False

    @contextlib.contextmanager
    def raw_file(self, path: str, mode: str = 'r', *args, **kwargs):
        buffer = io.StringIO()
        yield buffer
        self.files[path] = json.loads(buffer.getvalue())

    def process_updated_raw_file(self, path: str, allow_modify: bool = False) -> None:
        pass


class _Archive:
    def __init__(self, upload_id: str, context: _InMemory) -> None:
        # the parser builds its references from the upload id: the real
        # one, so they read as in NOMAD
        self.metadata = type('Metadata', (), {'upload_id': upload_id})()
        self.m_context = context
        self.data = None


class _Quiet:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def parser_available() -> bool:
    try:
        importlib.import_module(BATCH_PARSER_MODULE)
    except ImportError:
        return False
    return True


def expected_files(xlsx: bytes, upload_id: str) -> dict[str, dict]:
    """The entry files the batch parser makes of the sheet, by file name.
    Blocking: run it in a thread. Raises ImportError without the parser,
    and whatever the parser raises on a sheet it can't read."""
    parser = importlib.import_module(BATCH_PARSER_MODULE)
    context = _InMemory()
    with tempfile.TemporaryDirectory() as directory:
        # pandas reads the sheet twice: a path, not a stream
        sheet = Path(directory) / 'sheet.xlsx'
        sheet.write_bytes(xlsx)
        parser.PeroTFExperimentParser().parse(
            str(sheet), _Archive(upload_id, context), _Quiet()
        )
    return context.files


async def nomad_files(client: httpx.AsyncClient, upload_id: str) -> dict[str, bytes]:
    """The upload's entry files at its top level, where the parser writes."""
    files = await read_raw_files(client, upload_id, ENTRY_FILES)
    # a published upload may be served as its whole zip, unfiltered
    return {
        name: content
        for name, content in files.items()
        if '/' not in name and name.endswith(ENTRY_SUFFIX)
    }


def differences(
    expected: dict[str, dict], actual: dict[str, bytes]
) -> list[Difference]:
    """Expected (the parser's files) against actual (NOMAD's raw files)."""
    found: list[Difference] = []
    for name in sorted(expected.keys() | actual.keys()):
        if name not in actual:
            found.append(_whole('entry_missing', name, expected[name]))
            continue
        try:
            nomad = json.loads(actual[name])
        except ValueError:
            nomad = None
        if name not in expected:
            if isinstance(nomad, dict) and _m_def(nomad) in BATCH_ENTRY_M_DEFS:
                found.append(_whole('entry_only_in_nomad', name, nomad))
            continue
        if not isinstance(nomad, dict):
            found.append(_whole('entry_unreadable', name, expected[name]))
            continue
        found.extend(_entry(name, expected[name], nomad))
    return found


def _m_def(archive: dict) -> str | None:
    data = archive.get('data')
    return data.get('m_def') if isinstance(data, dict) else None


def _whole(kind: str, name: str, archive: dict) -> Difference:
    return Difference(
        kind=kind, file=name, path='', entry=entry_label(name, archive), field=''
    )


def _entry(name: str, excel: dict, nomad: dict) -> list[Difference]:
    entry = entry_label(name, excel)
    definition = _definition(_m_def(excel))
    return [
        Difference(
            kind=kind,
            file=name,
            path=path,
            entry=entry,
            field=field_label(path, definition),
            excel=a,
            nomad=b,
        )
        for kind, path, a, b in _compare(excel.get('data'), nomad.get('data'), '')
    ]


def _compare(excel, nomad, path: str):
    """(kind, path, excel, nomad) for every field the two disagree on,
    walking the fields the sheet sets; fields only NOMAD has are listed
    once, at the top of what is missing in the sheet."""
    if isinstance(excel, dict) and isinstance(nomad, dict):
        for key, value in excel.items():
            yield from _compare(value, nomad.get(key), _join(path, key))
        for key in sorted(nomad.keys() - excel.keys()):
            if not _derived(key):
                yield 'only_in_nomad', _join(path, key), None, nomad[key]
        return
    if isinstance(excel, list) and isinstance(nomad, list) and _has_sections(excel):
        for i, value in enumerate(excel):
            item = nomad[i] if i < len(nomad) else None
            yield from _compare(value, item, f'{path}[{i}]')
        for i in range(len(excel), len(nomad)):
            yield 'only_in_nomad', f'{path}[{i}]', None, nomad[i]
        return
    if not _same(excel, nomad):
        yield 'differs', path, excel, nomad


def _join(path: str, key: str) -> str:
    return f'{path}.{key}' if path else key


def _has_sections(values: list) -> bool:
    return any(isinstance(v, dict) for v in values)


def _derived(key: str) -> bool:
    return key in DERIVED_FIELDS or key.startswith(DERIVED_PREFIXES)


def _same(a, b) -> bool:
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if _number(a) and _number(b):
        if math.isnan(a) and math.isnan(b):
            return True
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
    if isinstance(a, str) and isinstance(b, str):
        # the parser's references end '#data', NOMAD's processed ones '#/data'
        return a.replace('#/data', '#data') == b.replace('#/data', '#data')
    return a == b


def _number(value) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def entry_label(name: str, archive: dict) -> str:
    """'1_0_cleaning.archive.json' -> 'Step 1, cleaning'. The parser's file
    names hold the step's column group and the row of its first sample; a
    group other than the step's first is told apart by its first sample."""
    stem = name.removesuffix(ENTRY_SUFFIX)
    data = archive.get('data') if isinstance(archive, dict) else None
    m_def = data.get('m_def') if isinstance(data, dict) else None
    if m_def == _PACKAGE + 'peroTF_Sample':
        return f'Sample {stem}'
    if m_def == _PACKAGE + 'peroTF_Batch':
        return f'Batch {stem}'
    if match := _SUBSTRATE_RE.fullmatch(stem):
        # its number is the sheet's data row; two header rows above
        return f'Substrate, Excel row {int(match[1]) + 3}'
    if match := _STEP_RE.fullmatch(stem):
        label = f'Step {match[1]} {match[3].replace("_", " ")}'
        first = _first_sample(data)
        return f'{label} (from {first})' if first and match[2] != '0' else label
    return stem


def _first_sample(data) -> str | None:
    samples = data.get('samples') if isinstance(data, dict) else None
    if isinstance(samples, list) and samples and isinstance(samples[0], dict):
        return samples[0].get('lab_id')
    return None


def field_label(path: str, definition=None) -> str:
    """'cleaning[0].time' -> 'cleaning 1 · time [s]', a path; the unit from the
    schema when its definition is known."""
    words = []
    for part in path.split('.'):
        match = _ITEM_RE.fullmatch(part)
        name = match[1] if match else part
        item = f' {int(match[2]) + 1}' if match else ''
        words.append(name.replace('_', ' ') + item)
    unit = _unit(definition, path)
    return ' · '.join(words) + (f' [{unit}]' if unit else '')


def _definition(m_def: str | None):
    """The schema section an entry's `m_def` names; None when it can't be
    loaded."""
    if not m_def or '.' not in m_def:
        return None
    module, _, name = m_def.rpartition('.')
    try:
        return getattr(importlib.import_module(module), name).m_def
    except (ImportError, AttributeError):
        return None


def _unit(definition, path: str) -> str | None:
    section = definition
    parts = path.split('.')
    for i, part in enumerate(parts):
        if section is None:
            return None
        match = _ITEM_RE.fullmatch(part)
        name = match[1] if match else part
        if i == len(parts) - 1:
            quantity = section.all_quantities.get(name)
            unit = getattr(quantity, 'unit', None)
            return f'{unit:~P}' if unit is not None else None
        sub_section = section.all_sub_sections.get(name)
        section = sub_section.sub_section if sub_section is not None else None
    return None
