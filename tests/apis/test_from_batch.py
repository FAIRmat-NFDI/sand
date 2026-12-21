"""A new sheet copied from a batch sheet in NOMAD, against a fake NOMAD."""

import json
from http import HTTPStatus

import httpx
import pytest
from nomad_fakes import UPLOAD, FakeServices, api
from synthetic_sheet import SAMPLE_LABELS, edited, letter, with_formula_results

from sand.apis.routers import sheets
from sand.services.nomad_api import NomadAPIError
from sand.sheet_edit import catalog
from sand.sheet_edit.session import COPIED_FROM_FILE, ORIGINAL_FILE

pytestmark = pytest.mark.asyncio

BATCH_UPLOAD = 'batch-upload'
BATCH_FILE = 'sheets/KIT_S_20250802_B2_0.xlsx'


@pytest.fixture
def services(monkeypatch) -> FakeServices:
    async def mainfile(client, upload_id, entry_id, step):
        assert (upload_id, entry_id) == (BATCH_UPLOAD, 'batch-entry')
        return BATCH_FILE

    async def project(client, upload_id):
        return {BATCH_UPLOAD: 'Stability series'}.get(upload_id)

    monkeypatch.setattr(sheets, 'entry_mainfile', mainfile)
    monkeypatch.setattr(sheets, 'upload_name', project)
    return FakeServices()


async def copy(services, **body):
    async with api(services) as client:
        return await client.post(
            '/api/input-collections/from-batch',
            json={'upload_id': BATCH_UPLOAD, 'entry_id': 'batch-entry', **body},
        )


async def origin(services):
    async with api(services) as client:
        return await client.get(f'/api/input-collections/{UPLOAD}/origin')


async def test_a_batch_in_nomad_becomes_a_new_sheet(services, synthetic_xlsx):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}

    response = await copy(services)

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert response.json()['name'] == 'KIT_S_20250802_B2_0 (draft)'
    assert services.created == ['KIT_S_20250802_B2_0 (draft)']
    # the download name of the original
    assert services.descriptions == ['KIT_S_20250802_B2_0.xlsx']
    assert services.writer.files[ORIGINAL_FILE] == synthetic_xlsx
    assert json.loads(services.writer.files[COPIED_FROM_FILE]) == {
        'upload_id': BATCH_UPLOAD,
        'entry_id': 'batch-entry',
        'name': 'KIT_S_20250802_B2_0',
    }
    # the batch in NOMAD stays as it is
    assert services.writer.elsewhere[BATCH_UPLOAD] == {BATCH_FILE: synthetic_xlsx}
    # a published upload refuses a wait for it to be writable
    assert services.writer.reads_elsewhere == [(BATCH_UPLOAD, BATCH_FILE, False)]


async def test_a_copy_takes_the_name_given(services, synthetic_xlsx):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}

    response = await copy(services, name=' 300nm batch ')

    assert response.json()['name'] == '300nm batch'


async def test_a_batch_sheet_sand_cannot_read_is_refused(services):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: b'not a workbook'}

    response = await copy(services)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()['detail']['problems']
    assert services.created == []


async def test_a_batch_sheet_gone_is_said(services):
    response = await copy(services)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert 'KIT_S_20250802_B2_0.xlsx' in response.json()['detail']
    assert services.created == []


async def test_a_copy_says_where_it_came_from(services, synthetic_xlsx):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}
    await copy(services)

    response = await origin(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json() == {
        'upload_id': BATCH_UPLOAD,
        'entry_id': 'batch-entry',
        'name': 'KIT_S_20250802_B2_0',
        'upload_url': f'http://nomad/{BATCH_UPLOAD}',
        # the batch's upload, the project in NOMAD's GUI
        'project': 'Stability series',
        'check': None,
    }


@pytest.mark.parametrize(
    'error',
    [
        NomadAPIError(503, 'NOMAD is down', step='upload_name'),
        httpx.ReadTimeout('timed out'),
    ],
)
async def test_an_origin_whose_project_cannot_be_read_is_still_shown(
    services, synthetic_xlsx, monkeypatch, error
):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}
    await copy(services)

    async def down(client, upload_id):
        raise error

    monkeypatch.setattr(sheets, 'upload_name', down)
    body = (await origin(services)).json()

    assert body['name'] == 'KIT_S_20250802_B2_0'
    assert body['project'] == ''


async def test_an_uploaded_sheet_came_from_no_batch(services):
    response = await origin(services)

    assert response.status_code == HTTPStatus.OK
    assert response.json() is None


async def test_a_damaged_record_is_no_origin(services):
    services.writer.files[COPIED_FROM_FILE] = json.dumps({'upload_id': 'x'}).encode()

    response = await origin(services)

    assert response.status_code == HTTPStatus.OK
    assert response.json() is None


async def test_a_half_made_copy_is_taken_back(services, synthetic_xlsx):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}
    services.writer.failing = True

    response = await copy(services)

    assert response.status_code >= HTTPStatus.BAD_REQUEST
    assert services.deleted == [UPLOAD]


async def test_a_copy_that_cannot_be_taken_back_is_named(services, synthetic_xlsx):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}
    services.writer.failing = True
    services.undeletable = True

    response = await copy(services)

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()['detail'] == (
        f'NOMAD is down; the half-made draft {UPLOAD} could not be removed either'
    )


async def test_a_batch_sheet_with_problems_is_refused(services, synthetic_xlsx):
    def rename_info(ws):
        ws['A1'] = 'Info'

    broken = edited(synthetic_xlsx, rename_info)
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: broken}

    response = await copy(services)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert (
        "cell A1 must be 'Experiment Info' (found 'Info')"
        in (response.json()['detail']['problems'])
    )
    assert services.created == []


async def test_the_real_kit_sheet_is_copied_as_it_is(services, real_kit_xlsx):
    # a round trip through openpyxl would lose its formula results
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: real_kit_xlsx}

    response = await copy(services)

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert services.writer.files[ORIGINAL_FILE] == real_kit_xlsx


# the check of NOMAD against the batch's Excel, asked before a copy

STEP = '1_0_cleaning.archive.json'
CLEANING = 'nomad_perotf.schema_packages.perotf_package.peroTF_Cleaning'


def cleaning(time) -> dict:
    return {'data': {'m_def': CLEANING, 'cleaning': [{'time': time}]}}


@pytest.fixture
def nomad_has(monkeypatch, services, synthetic_xlsx):
    """The batch's Excel in NOMAD, the entry files the parser makes of it
    (`parsed`), and the files in its upload (`stored`)."""
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}
    seen = {}

    def parse(xlsx, upload_id):
        seen['parsed'] = (xlsx, upload_id)
        return {STEP: cleaning(15.0)}

    async def stored(client, upload_id):
        seen['read'] = upload_id
        return {STEP: json.dumps(cleaning(100)).encode()}

    monkeypatch.setattr(sheets, 'expected_files', parse)
    monkeypatch.setattr(sheets, 'nomad_files', stored)
    return seen


async def check(services):
    async with api(services) as client:
        return await client.get(f'/api/batches/{BATCH_UPLOAD}/batch-entry/check')


async def test_the_check_lists_what_differs(services, nomad_has, synthetic_xlsx):
    response = await check(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json() == {
        'checked': True,
        'reason': None,
        'differences': [
            {
                'kind': 'differs',
                'file': STEP,
                'path': 'cleaning[0].time',
                'entry': 'Step 1 cleaning',
                'field': 'cleaning 1 · time',
                'excel': 15.0,
                'nomad': 100,
            }
        ],
    }
    # the batch's own Excel and upload; nothing is written
    assert nomad_has == {
        'parsed': (synthetic_xlsx, BATCH_UPLOAD),
        'read': BATCH_UPLOAD,
    }
    assert services.created == []


async def test_without_the_parser_it_is_not_checked(services, nomad_has, monkeypatch):
    def missing(xlsx, upload_id):
        raise ImportError('no parser')

    monkeypatch.setattr(sheets, 'expected_files', missing)

    response = await check(services)

    assert response.status_code == HTTPStatus.OK
    assert response.json()['checked'] is False
    assert 'not installed' in response.json()['reason']


async def test_a_sheet_the_parser_cannot_read_is_not_checked(
    services, nomad_has, monkeypatch
):
    def fails(xlsx, upload_id):
        raise IndexError('list index out of range')

    monkeypatch.setattr(sheets, 'expected_files', fails)

    response = await check(services)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {
        'checked': False,
        'reason': "the lab's parser could not read this Excel",
        'differences': [],
    }


async def test_nomad_failing_is_an_error(services, nomad_has, monkeypatch):
    async def fails(client, upload_id):
        raise NomadAPIError(500, 'down', step='read_raw_files')

    monkeypatch.setattr(sheets, 'nomad_files', fails)

    response = await check(services)

    assert response.status_code == HTTPStatus.BAD_GATEWAY


async def test_a_batch_sheet_gone_is_not_checked_but_said(services):
    response = await check(services)

    assert response.status_code == HTTPStatus.NOT_FOUND


async def test_the_check_shown_is_kept_with_the_copy(services, synthetic_xlsx):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}
    shown = {
        'checked': True,
        'reason': None,
        'differences': [
            {
                'kind': 'entry_only_in_nomad',
                'file': '3_5_x.archive.json',
                'path': '',
                'entry': 'Step 3, x',
                'field': '',
                'excel': None,
                'nomad': None,
            }
        ],
    }

    await copy(services, check=shown)

    assert json.loads(services.writer.files[COPIED_FROM_FILE])['check'] == shown
    assert (await origin(services)).json()['check'] == shown


async def test_a_damaged_check_record_leaves_the_origin(services):
    services.writer.files[COPIED_FROM_FILE] = json.dumps(
        {'upload_id': 'u', 'entry_id': 'e', 'name': 'n', 'check': {'oops': 1}}
    ).encode()

    response = await origin(services)

    assert response.json()['name'] == 'n'
    assert response.json()['check'] is None


# a batch's Excel as a sheet view, to tell the batches apart


async def batch_view(services):
    async with api(services) as client:
        return await client.get(f'/api/batches/{BATCH_UPLOAD}/batch-entry/view')


async def test_a_batch_is_shown_as_its_excel(services, synthetic_xlsx):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}

    response = await batch_view(services)

    assert response.status_code == HTTPStatus.OK, response.text
    body = response.json()
    assert body['info']['samples'] > 0
    assert body['steps']
    assert services.created == []  # nothing made, only read


async def test_a_batch_excel_sand_cannot_read_has_no_view(services):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: b'not a workbook'}

    response = await batch_view(services)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()['detail']['problems']


# a draft starts with its own Date, Project_Name, Batch, Subbatch


@pytest.fixture
def ided(synthetic_xlsx) -> bytes:
    """Every sample's Nomad ID as Excel stored it."""
    column = letter('Experiment Info', 'Nomad ID')
    return with_formula_results(
        synthetic_xlsx,
        {
            f'{column}{3 + i}': f'KIT_Synth_20250101_B1_0_{label}'
            for i, label in enumerate(SAMPLE_LABELS)
        },
    )


async def start_fields(services):
    async with api(services) as client:
        return await client.get(f'/api/batches/{BATCH_UPLOAD}/batch-entry/start-fields')


async def test_the_fields_a_draft_can_start_with(services, ided):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: ided}

    response = await start_fields(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json()['fields'][0] == {
        'header': 'Date',
        'values': ['20250101'],
        'editable': True,
        'why_kept': '',
    }
    assert [f['header'] for f in response.json()['fields']] == [
        'Date',
        'Project_Name',
        'Batch',
        'Subbatch',
    ]


async def test_a_copy_starts_with_the_fields_given(services, ided):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: ided}

    response = await copy(services, fields={'Date': '20261221', 'Batch': 'B1'})

    assert response.status_code == HTTPStatus.CREATED, response.text
    copied = catalog.build(services.writer.files[ORIGINAL_FILE])
    assert copied.samples[0].nomad_id == 'KIT_Synth_20261221_B1_0_1'
    # what changed is kept with where it came from
    assert json.loads(services.writer.files[COPIED_FROM_FILE])['started_with'] == {
        'Date': ['20250101', '20261221']
    }
    assert services.writer.elsewhere[BATCH_UPLOAD] == {BATCH_FILE: ided}


async def test_a_field_the_nomad_ids_cannot_take_makes_no_copy(services, ided):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: ided}

    response = await copy(services, fields={'Date': '21.12.2026'})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert 'YYYYMMDD' in response.json()['detail']
    assert services.created == []


async def test_an_excel_whose_nomad_ids_sand_cannot_recalculate_keeps_them(
    services, synthetic_xlsx
):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}

    fields = (await start_fields(services)).json()['fields']
    response = await copy(services, fields={'Date': '20261221'})

    assert {f['editable'] for f in fields} == {False}
    assert 'recalculate' in fields[0]['why_kept']
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert services.created == []


async def test_text_in_a_number_column_makes_no_copy(services, ided):
    services.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: ided}

    response = await copy(services, fields={'Subbatch': 'a'})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert 'not a number' in response.json()['detail']
    assert services.created == []
