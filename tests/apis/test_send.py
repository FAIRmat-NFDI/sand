"""Sending the sheet to a NOMAD upload of its own, against a fake NOMAD."""

from http import HTTPStatus

import pytest
from nomad_fakes import COLLECTION, UPLOAD, FakeServices, api, note
from synthetic_sheet import letter, with_formula_results
from test_confirm_export import put_final, put_status

from sand.services.sending import SentBatch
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
def services() -> FakeServices:
    return FakeServices()


async def send(services):
    async with api(services) as client:
        return await client.post(
            f'/api/input-collections/{UPLOAD}/send',
            params={'collection_entry_id': COLLECTION},
        )


async def sent(services):
    async with api(services) as client:
        return await client.get(
            f'/api/input-collections/{UPLOAD}/sent',
            params={'collection_entry_id': COLLECTION},
        )


async def test_an_unedited_sheet_is_sent_as_the_batch(services, sheet):
    services.writer.files[ORIGINAL_FILE] = sheet

    response = await send(services)

    assert response.status_code == HTTPStatus.CREATED, response.text
    # named as the parser names the batch: the Nomad ID without the sample
    assert services.sends == [('KIT_Synth_20250101_B1_0.xlsx', sheet)]
    assert response.json() == {
        'upload_id': 'data-upload',
        'entry_id': 'sheet-entry',
        'upload_url': 'http://nomad/data-upload',
        'name': 'KIT_Synth_20250101_B1_0',
    }


async def test_the_edited_sheet_is_sent_once_every_edit_is_decided(services, sheet):
    services.writer.files[ORIGINAL_FILE] = b'not this one'
    put_final(services, sheet)

    response = await send(services)

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert services.sends == [('KIT_Synth_20250101_B1_0.xlsx', sheet)]


async def test_nothing_is_sent_while_an_edit_waits(services, sheet):
    put_final(services, sheet)
    undecided = {
        'input': 1,
        'entry_id': 'n1',
        'text': 'speed 4000',
        'ready': [{'key': 'k3', 'line': 'speed 3000 → 4000'}],
        'confirmed': [],
    }
    put_status(services, final=sha256(sheet), inputs=[undecided])

    response = await send(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'decide' in response.json()['detail'].lower(), response.text
    assert services.sends == []


async def test_nothing_is_sent_while_an_update_is_not_read(services, sheet):
    put_final(services, sheet)
    services.inputs = [note('n1', 'speed 4000'), note('n2', 'time 40')]

    response = await send(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'not read' in response.json()['detail'], response.text
    assert services.sends == []


async def test_the_link_is_read_once_the_upload_is_idle(services, sheet):
    # the link of a send that timed out has landed by then
    services.writer.files[ORIGINAL_FILE] = sheet

    await send(services)

    assert services.sent_waits == [True]


async def test_a_sheet_without_a_nomad_id_is_not_sent(services, synthetic_xlsx):
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx  # no stored Nomad IDs

    response = await send(services)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert services.sends == []


async def test_where_the_sheet_was_sent(services, sheet):
    assert (await sent(services)).json() is None

    services.writer.files[ORIGINAL_FILE] = sheet
    await send(services)

    body = (await sent(services)).json()
    assert body['upload_url'] == 'http://nomad/data-upload'
    assert body['name'] == 'KIT_Synth_20250101_B1_0'


async def test_nothing_is_sent_before_the_first_reading(services, sheet):
    # updates said, no job has read them yet: the uploaded sheet is not it
    services.writer.files[ORIGINAL_FILE] = sheet
    services.inputs = [note('n1', 'speed 4000')]

    response = await send(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert services.sends == []


async def test_nothing_is_sent_after_a_failed_first_reading(services, sheet):
    services.writer.files[ORIGINAL_FILE] = sheet
    services.inputs = [note('n1', 'speed 4000')]
    put_status(services, phase='failed', inputs=[])

    response = await send(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'not read yet' in response.json()['detail']
    assert services.sends == []


async def test_every_nomad_id_is_looked_up(services, sheet):
    services.writer.files[ORIGINAL_FILE] = sheet

    await send(services)

    assert services.asked_ids == [
        'KIT_Synth_20250101_B1_0_1',
        'KIT_Synth_20250101_B1_0_2',
    ]


async def test_nothing_is_sent_with_a_nomad_id_in_nomad_already(services, sheet):
    # e.g. a copy of last month's sheet, the date not changed
    services.writer.files[ORIGINAL_FILE] = sheet
    services.in_nomad = {'KIT_Synth_20250101_B1_0_2'}

    response = await send(services)

    assert response.status_code == HTTPStatus.CONFLICT
    detail = response.json()['detail']
    assert "1 of the draft's Nomad IDs is in NOMAD already" in detail
    assert 'KIT_Synth_20250101_B1_0_2' in detail
    assert services.sends == []


async def test_the_upload_a_failed_send_left_does_not_take_the_ids(services, sheet):
    # it is deleted before the IDs are looked up
    services.writer.files[ORIGINAL_FILE] = sheet
    services.in_nomad = services.left_ids = {'KIT_Synth_20250101_B1_0_1'}

    response = await send(services)

    assert response.status_code == HTTPStatus.CREATED, response.text


async def test_nothing_is_sent_with_a_nomad_id_twice(services, synthetic_xlsx):
    twice = with_formula_results(
        synthetic_xlsx,
        {
            f'{NOMAD_ID_COLUMN}3': 'KIT_Synth_20250101_B1_0_1',
            f'{NOMAD_ID_COLUMN}4': 'KIT_Synth_20250101_B1_0_1',
        },
    )
    services.writer.files[ORIGINAL_FILE] = twice

    response = await send(services)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert 'more than one sample' in response.json()['detail']
    assert services.asked_ids == []  # refused before asking NOMAD
    assert services.sends == []


async def test_a_long_list_of_taken_ids_is_counted(services, synthetic_xlsx):
    ids = {
        f'{NOMAD_ID_COLUMN}{r}': f'KIT_Synth_20250101_B1_0_{r - 2}' for r in range(3, 8)
    }
    services.writer.files[ORIGINAL_FILE] = with_formula_results(synthetic_xlsx, ids)
    services.in_nomad = set(ids.values())

    response = await send(services)

    detail = response.json()['detail']
    assert "5 of the draft's Nomad IDs are in NOMAD already" in detail
    assert 'KIT_Synth_20250101_B1_0_3 and 2 more' in detail


# a sent sheet is done: its batch is in NOMAD


@pytest.fixture
def sent_once(services, sheet):
    services.writer.files[ORIGINAL_FILE] = sheet
    services.sent = SentBatch('data-upload', 'sheet-entry', 'KIT_Synth_20250101_B1_0')
    return services


async def test_a_sent_sheet_is_not_sent_again(sent_once, sheet):
    put_final(sent_once, sheet)
    files = dict(sent_once.writer.files)

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'start a new draft from it' in response.json()['detail']
    assert sent_once.sends == []
    assert sent_once.writer.files == files
    # a send that timed out has its link landed before
    assert sent_once.sent_waits == [True]


@pytest.mark.parametrize(
    ('method', 'path', 'body'),
    [
        ('post', 'edits/confirm', {'keys': ['k']}),
        ('post', 'edits/round', {'reject': [], 'restore': ['k']}),
        ('post', 'edits/reset', None),
        ('post', 'edit-async', None),
        ('post', 'notes', {'text': 'spin at 4500 rpm'}),
        ('post', 'inputs/n1/text', {'text': 'spin at 4500 rpm'}),
        ('post', 'inputs/n1/label', {'label': 'step 3'}),
        ('delete', 'inputs/n1', None),
    ],
)
async def test_a_sent_sheet_cannot_change(sent_once, method, path, body):
    sent_once.inputs = [note('n1', 'spin at 4000 rpm')]
    files = dict(sent_once.writer.files)

    async with api(sent_once) as client:
        response = await client.request(
            method.upper(),
            f'/api/input-collections/{UPLOAD}/{path}',
            params={'collection_entry_id': COLLECTION},
            json=body,
        )

    assert response.status_code == HTTPStatus.CONFLICT, response.text
    assert 'cannot change any more' in response.json()['detail']
    assert sent_once.writer.files == files
    assert sent_once.notes == sent_once.revised == sent_once.removed == []


async def test_a_sent_sheet_takes_no_recording(sent_once):
    async with api(sent_once) as client:
        response = await client.post(
            f'/api/input-collections/{UPLOAD}/audio',
            params={'collection_entry_id': COLLECTION},
            files={'file': ('a.webm', b'audio', 'audio/webm')},
        )

    assert response.status_code == HTTPStatus.CONFLICT, response.text
    assert sent_once.recordings == []
