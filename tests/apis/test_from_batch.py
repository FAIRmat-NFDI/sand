"""A new sheet copied from a batch sheet in NOMAD, against a fake NOMAD."""

import json
from http import HTTPStatus

import pytest
from nomad_fakes import UPLOAD, FakeVoice, api

from sand.apis.routers import input_collections
from sand.sheet_edit.session import COPIED_FROM_FILE, ORIGINAL_FILE

pytestmark = pytest.mark.asyncio

BATCH_UPLOAD = 'batch-upload'
BATCH_FILE = 'sheets/KIT_S_20250802_B2_0.xlsx'


@pytest.fixture
def voice(monkeypatch) -> FakeVoice:
    async def mainfile(client, upload_id, entry_id, step):
        assert (upload_id, entry_id) == (BATCH_UPLOAD, 'batch-entry')
        return BATCH_FILE

    monkeypatch.setattr(input_collections, 'entry_mainfile', mainfile)
    return FakeVoice()


async def copy(voice, **body):
    async with api(voice) as client:
        return await client.post(
            '/api/input-collections/from-batch',
            json={'upload_id': BATCH_UPLOAD, 'entry_id': 'batch-entry', **body},
        )


async def origin(voice):
    async with api(voice) as client:
        return await client.get(f'/api/input-collections/{UPLOAD}/origin')


async def test_a_batch_in_nomad_becomes_a_new_sheet(voice, synthetic_xlsx):
    voice.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}

    response = await copy(voice)

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert response.json()['name'] == 'KIT_S_20250802_B2_0 (copy)'
    assert voice.created == ['KIT_S_20250802_B2_0 (copy)']
    # the download name of the original
    assert voice.descriptions == ['KIT_S_20250802_B2_0.xlsx']
    assert voice.writer.files[ORIGINAL_FILE] == synthetic_xlsx
    assert json.loads(voice.writer.files[COPIED_FROM_FILE]) == {
        'upload_id': BATCH_UPLOAD,
        'entry_id': 'batch-entry',
        'name': 'KIT_S_20250802_B2_0',
    }
    # the batch in NOMAD stays as it is
    assert voice.writer.elsewhere[BATCH_UPLOAD] == {BATCH_FILE: synthetic_xlsx}
    # a published upload refuses a wait for it to be writable
    assert voice.writer.reads_elsewhere == [(BATCH_UPLOAD, BATCH_FILE, False)]


async def test_a_copy_takes_the_name_given(voice, synthetic_xlsx):
    voice.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}

    response = await copy(voice, name=' 300nm batch ')

    assert response.json()['name'] == '300nm batch'


async def test_a_batch_sheet_sand_cannot_read_is_refused(voice):
    voice.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: b'not a workbook'}

    response = await copy(voice)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()['detail']['problems']
    assert voice.created == []


async def test_a_batch_sheet_gone_is_said(voice):
    response = await copy(voice)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert 'KIT_S_20250802_B2_0.xlsx' in response.json()['detail']
    assert voice.created == []


async def test_a_copy_says_where_it_came_from(voice, synthetic_xlsx):
    voice.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}
    await copy(voice)

    response = await origin(voice)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json() == {
        'upload_id': BATCH_UPLOAD,
        'entry_id': 'batch-entry',
        'name': 'KIT_S_20250802_B2_0',
        'upload_url': f'http://nomad/{BATCH_UPLOAD}',
    }


async def test_an_uploaded_sheet_came_from_no_batch(voice):
    response = await origin(voice)

    assert response.status_code == HTTPStatus.OK
    assert response.json() is None


async def test_a_damaged_record_is_no_origin(voice):
    voice.writer.files[COPIED_FROM_FILE] = json.dumps({'upload_id': 'x'}).encode()

    response = await origin(voice)

    assert response.status_code == HTTPStatus.OK
    assert response.json() is None


async def test_a_half_made_copy_is_taken_back(voice, synthetic_xlsx):
    voice.writer.elsewhere[BATCH_UPLOAD] = {BATCH_FILE: synthetic_xlsx}
    voice.writer.failing = True

    response = await copy(voice)

    assert response.status_code >= HTTPStatus.BAD_REQUEST
    assert voice.deleted == [UPLOAD]
