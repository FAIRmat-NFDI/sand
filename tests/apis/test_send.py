"""Sending the sheet to a NOMAD upload of its own, against a fake NOMAD."""

from http import HTTPStatus

import pytest
from nomad_fakes import COLLECTION, UPLOAD, FakeVoice, api, note
from synthetic_sheet import letter, with_formula_results
from test_confirm_export import put_final, put_status

from sand.services.voice_eln import EntryHandle
from sand.sheet_edit.session import ORIGINAL_FILE
from sand.sheet_edit.workbook import sha256

pytestmark = pytest.mark.asyncio

NOMAD_ID_COLUMN = letter('Experiment Info', 'Nomad ID')


@pytest.fixture
def sheet(synthetic_xlsx) -> bytes:
    # the first two samples' Nomad IDs as Excel stored them
    return with_formula_results(
        synthetic_xlsx,
        {
            f'{NOMAD_ID_COLUMN}3': 'KIT_Synth_20250101_B1_0_1',
            f'{NOMAD_ID_COLUMN}4': 'KIT_Synth_20250101_B1_0_2',
        },
    )


@pytest.fixture
def voice() -> FakeVoice:
    return FakeVoice()


async def send(voice):
    async with api(voice) as client:
        return await client.post(
            f'/api/input-collections/{UPLOAD}/send',
            params={'collection_entry_id': COLLECTION},
        )


async def sent(voice):
    async with api(voice) as client:
        return await client.get(
            f'/api/input-collections/{UPLOAD}/sent',
            params={'collection_entry_id': COLLECTION},
        )


async def test_an_unedited_sheet_is_sent_as_the_batch(voice, sheet):
    voice.writer.files[ORIGINAL_FILE] = sheet

    response = await send(voice)

    assert response.status_code == HTTPStatus.CREATED, response.text
    # named as the parser names the batch: the Nomad ID without the sample
    assert voice.sends == [('KIT_Synth_20250101_B1_0.xlsx', sheet)]
    assert response.json() == {
        'upload_id': 'data-upload',
        'entry_id': 'sheet-entry',
        'upload_url': 'http://nomad/data-upload',
    }


async def test_the_edited_sheet_is_sent_once_every_edit_is_decided(voice, sheet):
    voice.writer.files[ORIGINAL_FILE] = b'not this one'
    put_final(voice, sheet)

    response = await send(voice)

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert voice.sends == [('KIT_Synth_20250101_B1_0.xlsx', sheet)]


async def test_nothing_is_sent_while_an_edit_waits(voice, sheet):
    put_final(voice, sheet)
    undecided = {
        'input': 1,
        'entry_id': 'n1',
        'text': 'speed 4000',
        'ready': [{'key': 'k3', 'line': 'speed 3000 → 4000'}],
        'confirmed': [],
    }
    put_status(voice, final=sha256(sheet), inputs=[undecided])

    response = await send(voice)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'decide' in response.json()['detail'].lower(), response.text
    assert voice.sends == []


async def test_nothing_is_sent_while_an_update_is_not_read(voice, sheet):
    put_final(voice, sheet)
    voice.inputs = [note('n1', 'speed 4000'), note('n2', 'time 40')]

    response = await send(voice)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'not read' in response.json()['detail'], response.text
    assert voice.sends == []


async def test_a_sheet_is_sent_once(voice, sheet):
    voice.writer.files[ORIGINAL_FILE] = sheet
    voice.sent = EntryHandle(upload_id='data-upload', entry_id='sheet-entry')

    response = await send(voice)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'http://nomad/data-upload' in response.json()['detail']
    assert voice.sends == []
    # once the upload is idle: the link of a send that timed out has landed
    assert voice.sent_waits == [True]


async def test_a_sheet_without_a_nomad_id_is_not_sent(voice, synthetic_xlsx):
    voice.writer.files[ORIGINAL_FILE] = synthetic_xlsx  # no stored Nomad IDs

    response = await send(voice)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert voice.sends == []


async def test_where_the_sheet_was_sent(voice, sheet):
    assert (await sent(voice)).json() is None

    voice.writer.files[ORIGINAL_FILE] = sheet
    await send(voice)

    assert (await sent(voice)).json()['upload_url'] == 'http://nomad/data-upload'


async def test_nothing_is_sent_before_the_first_reading(voice, sheet):
    # updates said, no job has read them yet: the uploaded sheet is not it
    voice.writer.files[ORIGINAL_FILE] = sheet
    voice.inputs = [note('n1', 'speed 4000')]

    response = await send(voice)

    assert response.status_code == HTTPStatus.CONFLICT
    assert voice.sends == []


async def test_nothing_is_sent_after_a_failed_first_reading(voice, sheet):
    voice.writer.files[ORIGINAL_FILE] = sheet
    voice.inputs = [note('n1', 'speed 4000')]
    put_status(voice, phase='failed', inputs=[])

    response = await send(voice)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'not read yet' in response.json()['detail']
    assert voice.sends == []


async def test_every_nomad_id_is_looked_up(voice, sheet):
    voice.writer.files[ORIGINAL_FILE] = sheet

    await send(voice)

    assert voice.asked_ids == ['KIT_Synth_20250101_B1_0_1', 'KIT_Synth_20250101_B1_0_2']


async def test_nothing_is_sent_with_a_nomad_id_in_nomad_already(voice, sheet):
    # e.g. a copy of last month's sheet, the date not changed
    voice.writer.files[ORIGINAL_FILE] = sheet
    voice.in_nomad = {'KIT_Synth_20250101_B1_0_2'}

    response = await send(voice)

    assert response.status_code == HTTPStatus.CONFLICT
    detail = response.json()['detail']
    assert "1 of the sheet's Nomad IDs is in NOMAD already" in detail
    assert 'KIT_Synth_20250101_B1_0_2' in detail
    assert voice.sends == []


async def test_the_upload_a_failed_send_left_does_not_take_the_ids(voice, sheet):
    # it is deleted before the IDs are looked up
    voice.writer.files[ORIGINAL_FILE] = sheet
    voice.in_nomad = voice.left_ids = {'KIT_Synth_20250101_B1_0_1'}

    response = await send(voice)

    assert response.status_code == HTTPStatus.CREATED, response.text


async def test_nothing_is_sent_with_a_nomad_id_twice(voice, synthetic_xlsx):
    twice = with_formula_results(
        synthetic_xlsx,
        {
            f'{NOMAD_ID_COLUMN}3': 'KIT_Synth_20250101_B1_0_1',
            f'{NOMAD_ID_COLUMN}4': 'KIT_Synth_20250101_B1_0_1',
        },
    )
    voice.writer.files[ORIGINAL_FILE] = twice

    response = await send(voice)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert 'more than one sample' in response.json()['detail']
    assert voice.asked_ids == []  # refused before asking NOMAD
    assert voice.sends == []


async def test_a_long_list_of_taken_ids_is_counted(voice, synthetic_xlsx):
    ids = {
        f'{NOMAD_ID_COLUMN}{r}': f'KIT_Synth_20250101_B1_0_{r - 2}' for r in range(3, 8)
    }
    voice.writer.files[ORIGINAL_FILE] = with_formula_results(synthetic_xlsx, ids)
    voice.in_nomad = set(ids.values())

    response = await send(voice)

    detail = response.json()['detail']
    assert "5 of the sheet's Nomad IDs are in NOMAD already" in detail
    assert 'KIT_Synth_20250101_B1_0_3 and 2 more' in detail
