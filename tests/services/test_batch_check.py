"""The check of a batch sheet against its entries in NOMAD."""

import io
import json
import sys
import types
import zipfile

import httpx
import pytest
from nomad.metainfo import MSection, Quantity, SubSection
from synthetic_sheet import letter, with_formula_results

from sand.services import batch_check
from sand.services.batch_check import (
    differences,
    entry_label,
    expected_files,
    field_label,
    nomad_files,
    parser_available,
)
from sand.services.nomad_api import NomadAPIError

BASE_URL = 'http://nomad.test/api/v1'
PACKAGE = 'nomad_perotf.schema_packages.perotf_package.'
SAMPLE = PACKAGE + 'peroTF_Sample'
CLEANING = PACKAGE + 'peroTF_Cleaning'


class Step(MSection):
    time = Quantity(type=float, unit='second')
    solvent = Quantity(type=str)


class Cleaning(MSection):
    name = Quantity(type=str)
    cleaning = SubSection(section_def=Step, repeats=True)


def cleaning(time=15.0, **more) -> dict:
    return {
        'data': {
            'm_def': CLEANING,
            'name': 'cleaning',
            'cleaning': [{'time': time, 'solvent': 'IPA'}],
            **more,
        }
    }


def raw(archive: dict) -> bytes:
    return json.dumps(archive).encode()


STEP = '1_0_cleaning.archive.json'


# what is compared


def test_the_same_entries_differ_nowhere():
    assert differences({STEP: cleaning()}, {STEP: raw(cleaning())}) == []


def test_a_number_written_as_an_integer_is_the_same():
    # the parser writes 15.0, NOMAD's form 15
    assert differences({STEP: cleaning(15.0)}, {STEP: raw(cleaning(15))}) == []


def test_a_field_edited_in_nomad():
    (found,) = differences({STEP: cleaning(15.0)}, {STEP: raw(cleaning(100))})

    assert found.kind == 'differs'
    assert found.path == 'cleaning[0].time'
    assert (found.excel, found.nomad) == (15.0, 100)
    assert found.entry == 'Step 1, cleaning'


def test_a_field_the_sheet_sets_but_nomad_lacks():
    nomad = cleaning()
    del nomad['data']['cleaning'][0]['solvent']

    (found,) = differences({STEP: cleaning()}, {STEP: raw(nomad)})

    assert (found.kind, found.path, found.excel, found.nomad) == (
        'differs',
        'cleaning[0].solvent',
        'IPA',
        None,
    )


def test_a_field_set_only_in_nomad():
    nomad = cleaning(description='film looked hazy')

    (found,) = differences({STEP: cleaning()}, {STEP: raw(nomad)})

    assert (found.kind, found.path, found.nomad) == (
        'only_in_nomad',
        'description',
        'film looked hazy',
    )


def test_a_section_added_in_nomad():
    nomad = cleaning()
    nomad['data']['cleaning'].append({'time': 5.0})

    (found,) = differences({STEP: cleaning()}, {STEP: raw(nomad)})

    assert (found.kind, found.path) == ('only_in_nomad', 'cleaning[1]')


def test_an_entry_saved_by_the_classic_gui_differs_only_where_edited():
    # it saves the processed entry: references as NOMAD writes them, and
    # the fields NOMAD fills in
    excel = cleaning(15.0, samples=[{'reference': '../uploads/u/archive/s1#data'}])
    nomad = cleaning(
        100,
        samples=[{'reference': '../uploads/u/archive/s1#/data', 'name': 'KIT_x_0_1'}],
        m_def_id='abc',
        datetime='2026-09-14T00:00:00+00:00',
        method='Cleaning',
        jv_history_efficiency=[18.2],
    )
    nomad['data']['cleaning'][0]['name'] = 'IPA 15 minute'

    (found,) = differences({STEP: excel}, {STEP: raw(nomad)})

    assert (found.kind, found.path) == ('differs', 'cleaning[0].time')


def test_a_field_added_by_hand_is_listed_in_order():
    nomad = cleaning(operator='tester', description='film looked hazy')

    found = differences({STEP: cleaning()}, {STEP: raw(nomad)})

    assert [d.path for d in found] == ['description', 'operator']


def test_a_flag_is_not_a_number():
    excel = {'data': {'m_def': CLEANING, 'done': True, 'count': 0}}
    nomad = {'data': {'m_def': CLEANING, 'done': 1, 'count': False}}

    found = differences({STEP: excel}, {STEP: raw(nomad)})

    assert [d.path for d in found] == ['done', 'count']


def test_no_number_on_both_sides_is_the_same():
    excel = {'data': {'m_def': CLEANING, 'speed': float('nan')}}

    assert differences({STEP: excel}, {STEP: raw(excel)}) == []


def test_a_list_of_values_is_one_field():
    excel = {'data': {'m_def': CLEANING, 'tags': [1, 2]}}
    nomad = {'data': {'m_def': CLEANING, 'tags': [1, 2, 3]}}

    (found,) = differences({STEP: excel}, {STEP: raw(nomad)})

    assert (found.kind, found.path, found.nomad) == ('differs', 'tags', [1, 2, 3])


def test_an_entry_missing_in_nomad():
    (found,) = differences({STEP: cleaning()}, {})

    assert (found.kind, found.file, found.path) == ('entry_missing', STEP, '')


def test_an_entry_of_the_parser_s_kinds_only_in_nomad():
    left = '3_5_spin_coating_PbI2.archive.json'
    leftover = {'data': {'m_def': PACKAGE + 'peroTF_SpinCoating'}}

    (found,) = differences({}, {left: raw(leftover)})

    assert (found.kind, found.entry) == (
        'entry_only_in_nomad',
        'Step 3, spin coating PbI2',
    )


def test_other_files_in_the_upload_are_left_out():
    measurement = {'data': {'m_def': PACKAGE + 'peroTF_JVmeasurement'}}
    files = {
        'jv.archive.json': raw(measurement),
        'notes.archive.json': raw({'data': {}}),
        'broken.archive.json': b'not json',
    }

    assert differences({}, files) == []


def test_an_entry_nomad_cannot_read():
    (found,) = differences({STEP: cleaning()}, {STEP: b'not json'})

    assert (found.kind, found.file) == ('entry_unreadable', STEP)


# how it is named for users


@pytest.mark.parametrize(
    ('name', 'data', 'label'),
    [
        ('KIT_x_0_1.archive.json', {'m_def': SAMPLE}, 'Sample KIT_x_0_1'),
        ('KIT_x_0.archive.json', {'m_def': PACKAGE + 'peroTF_Batch'}, 'Batch KIT_x_0'),
        ('2_substrate.archive.json', {}, 'Substrate, Excel row 5'),
        ('6_0_annealing.archive.json', {}, 'Step 6, annealing'),
        (
            '5_12_close_space_subimation_MAI+MABr.archive.json',
            {'samples': [{'lab_id': 'KIT_x_0_13'}, {'lab_id': 'KIT_x_0_14'}]},
            'Step 5, close space subimation MAI+MABr (from KIT_x_0_13)',
        ),
        ('odd.archive.json', {}, 'odd'),
    ],
)
def test_entry_labels(name, data, label):
    assert entry_label(name, {'data': data}) == label


def test_field_labels_with_and_without_a_unit():
    assert field_label('cleaning[0].time', Cleaning.m_def) == 'cleaning 1, time [s]'
    assert field_label('cleaning[1].solvent', Cleaning.m_def) == 'cleaning 2, solvent'
    assert field_label('cleaning[0].time') == 'cleaning 1, time'
    assert field_label('positon_in_experimental_plan') == 'positon in experimental plan'


def test_the_unit_comes_from_the_entry_s_schema(monkeypatch):
    schema = types.ModuleType('fake_schema')
    schema.Cleaning = Cleaning
    monkeypatch.setitem(sys.modules, 'fake_schema', schema)
    excel = {'data': {'m_def': 'fake_schema.Cleaning', 'cleaning': [{'time': 15.0}]}}
    nomad = {'data': {'m_def': 'fake_schema.Cleaning', 'cleaning': [{'time': 100}]}}

    (found,) = differences({STEP: excel}, {STEP: raw(nomad)})

    assert found.field == 'cleaning 1, time [s]'


# running the parser in memory


class _FakeParser:
    """Writes its entries the way the batch parser does (`create_archive`)."""

    def parse(self, mainfile, archive, logger):
        with open(mainfile, 'rb') as sheet:
            content = sheet.read().decode()
        logger.warning('ignored')
        context = archive.m_context
        name = 'KIT_x_0_1.archive.json'
        if not context.raw_path_exists(name):
            with context.raw_file(name, 'w') as out:
                json.dump(
                    {
                        'data': {
                            'lab_id': content,
                            'ref': f'../uploads/{archive.metadata.upload_id}/x',
                        }
                    },
                    out,
                )
            context.process_updated_raw_file(name, allow_modify=False)
        archive.data = 'set by the parser'


@pytest.fixture
def fake_parser(monkeypatch):
    module = types.ModuleType('fake_batch_parser')
    module.PeroTFExperimentParser = _FakeParser
    monkeypatch.setitem(sys.modules, 'fake_batch_parser', module)
    monkeypatch.setattr(batch_check, 'BATCH_PARSER_MODULE', 'fake_batch_parser')


def test_the_parser_s_files_are_kept_in_memory(fake_parser):
    files = expected_files(b'KIT_x_0_1', 'up-data')

    assert files == {
        'KIT_x_0_1.archive.json': {
            'data': {'lab_id': 'KIT_x_0_1', 'ref': '../uploads/up-data/x'}
        }
    }


def test_without_the_parser(monkeypatch):
    monkeypatch.setattr(batch_check, 'BATCH_PARSER_MODULE', 'no_such_parser_here')

    assert not parser_available()
    with pytest.raises(ImportError):
        expected_files(b'', 'up-data')


def test_with_the_parser(fake_parser):
    assert parser_available()


def test_the_lab_s_parser_on_the_synthetic_sheet(synthetic_xlsx):
    """Only where the lab's parser is installed (inside NOMAD)."""
    pytest.importorskip(batch_check.BATCH_PARSER_MODULE)
    column = letter('Experiment Info', 'Nomad ID')
    # the parser reads the Nomad IDs Excel stored, not the formulas
    sheet = with_formula_results(
        synthetic_xlsx,
        {
            f'{column}3': 'KIT_Synth_20250101_B1_0_1',
            f'{column}4': 'KIT_Synth_20250101_B1_0_2',
        },
    )

    files = expected_files(sheet, 'up-data')

    assert {
        'KIT_Synth_20250101_B1_0.archive.json',
        'KIT_Synth_20250101_B1_0_1.archive.json',
    } <= files.keys()
    actual = {name: raw(archive) for name, archive in files.items()}
    assert differences(files, actual) == []
    edited = json.loads(actual['KIT_Synth_20250101_B1_0_1.archive.json'])
    edited['data']['description'] = 'edited in NOMAD'
    actual['KIT_Synth_20250101_B1_0_1.archive.json'] = raw(edited)
    (found,) = differences(files, actual)
    assert (found.entry, found.path) == (
        'Sample KIT_Synth_20250101_B1_0_1',
        'description',
    )


# reading NOMAD's files


def zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


async def read(handler) -> dict[str, bytes]:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url=BASE_URL
    ) as client:
        return await nomad_files(client, 'up-data')


@pytest.mark.asyncio
async def test_nomad_s_files_come_in_one_zip():
    requests = []

    def nomad(request):
        requests.append(request)
        return httpx.Response(
            200,
            content=zipped(
                {
                    STEP: b'{}',
                    'sheet_edit/x.archive.json': b'{}',  # not where the parser writes
                }
            ),
        )

    assert await read(nomad) == {STEP: b'{}'}
    (request,) = requests
    assert request.url.path == '/api/v1/uploads/up-data/raw/'
    assert request.url.params['compress'] == 'true'
    assert request.url.params['re_pattern'] == r'^[^/]*\.archive\.json$'


@pytest.mark.asyncio
async def test_no_files_in_nomad():
    assert await read(lambda request: httpx.Response(200, content=zipped({}))) == {}


@pytest.mark.asyncio
async def test_a_missing_upload_is_an_error_not_an_empty_one():
    with pytest.raises(NomadAPIError):
        await read(lambda request: httpx.Response(404, json={'detail': 'not found'}))


@pytest.mark.asyncio
async def test_an_unfiltered_zip_keeps_only_the_entry_files():
    # a published upload may be served as its whole zip
    files = {STEP: b'{}', 'jv.txt': b'1,2', 'sheet.xlsx': b'x'}

    assert await read(lambda request: httpx.Response(200, content=zipped(files))) == {
        STEP: b'{}'
    }


@pytest.mark.asyncio
async def test_not_a_zip():
    with pytest.raises(NomadAPIError):
        await read(lambda request: httpx.Response(200, content=b'oops'))
