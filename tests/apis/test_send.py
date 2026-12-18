"""Sending the sheet to a NOMAD upload of its own, against a fake NOMAD."""

import json
from http import HTTPStatus

import pytest
from nomad_fakes import COLLECTION, UPLOAD, FakeServices, api, note
from synthetic_sheet import letter, with_formula_results
from test_confirm_export import put_final, put_status

from sand.services.input_collections import EntryHandle
from sand.sheet_edit.session import ORIGINAL_FILE, SENT_FILE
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
    # what NOMAD gets is recorded: sent again, it may be overwritten
    assert json.loads(services.writer.files[SENT_FILE]) == {
        COLLECTION: {
            'file_name': 'KIT_Synth_20250101_B1_0.xlsx',
            'before': None,
            'sent': sha256(sheet),
        }
    }
    assert response.json() == {
        'upload_id': 'data-upload',
        'entry_id': 'sheet-entry',
        'upload_url': 'http://nomad/data-upload',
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

    assert (await sent(services)).json()['upload_url'] == 'http://nomad/data-upload'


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
    assert "1 of the sheet's Nomad IDs is in NOMAD already" in detail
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
    assert "5 of the sheet's Nomad IDs are in NOMAD already" in detail
    assert 'KIT_Synth_20250101_B1_0_3 and 2 more' in detail


BATCH_FILE = 'KIT_Synth_20250101_B1_0.xlsx'


def with_ids(synthetic_xlsx, *ids: str) -> bytes:
    """The sheet with these Nomad IDs from the first sample on."""
    cells = {f'{NOMAD_ID_COLUMN}{row}': i for row, i in enumerate(ids, start=3)}
    return with_formula_results(synthetic_xlsx, cells)


IDS = ('KIT_Synth_20250101_B1_0_1', 'KIT_Synth_20250101_B1_0_2')


@pytest.fixture
def sent_once(services, sheet):
    """The sheet as sent before: its upload, its file and the record."""
    services.writer.files[ORIGINAL_FILE] = sheet
    services.sent = EntryHandle(upload_id='data-upload', entry_id='sheet-entry')
    services.writer.elsewhere['data-upload'] = {BATCH_FILE: sheet}
    record(services, before=None, sent=sha256(sheet))
    return services


def record(services, **hashes):
    services.writer.files[SENT_FILE] = json.dumps(
        {COLLECTION: {'file_name': BATCH_FILE, **hashes}}
    ).encode()


@pytest.fixture
def more(synthetic_xlsx) -> bytes:
    """The sheet sent, a sample added."""
    return with_ids(synthetic_xlsx, *IDS, 'KIT_Synth_20250101_B1_0_3')


async def test_a_sheet_is_sent_again_into_its_upload(sent_once, sheet, more):
    # a sample added: only its Nomad ID is looked up in NOMAD
    put_final(sent_once, more)

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert response.json()['upload_id'] == 'data-upload'
    assert sent_once.writer.elsewhere['data-upload'] == {BATCH_FILE: more}
    assert sent_once.asked_ids == ['KIT_Synth_20250101_B1_0_3']
    assert json.loads(sent_once.writer.files[SENT_FILE]) == {
        COLLECTION: {
            'file_name': BATCH_FILE,
            'before': sha256(sheet),
            'sent': sha256(more),
        }
    }


async def test_an_unchanged_sheet_is_not_sent_again(sent_once, sheet):
    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'in NOMAD already' in response.json()['detail']
    assert sent_once.sends == []


async def test_a_published_batch_is_not_sent_again(sent_once, more):
    put_final(sent_once, more)
    sent_once.published = True

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'published' in response.json()['detail']
    assert sent_once.sends == []


async def test_a_sheet_changed_in_nomad_is_not_overwritten(sent_once, more):
    sent_once.writer.elsewhere['data-upload'][BATCH_FILE] = b'changed in NOMAD'
    put_final(sent_once, more)

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'changed there' in response.json()['detail']
    assert sent_once.writer.elsewhere['data-upload'][BATCH_FILE] == b'changed in NOMAD'


async def test_an_older_sheet_put_back_in_nomad_is_not_overwritten(
    sent_once, sheet, more
):
    # `more` was sent after `sheet`: its added sample has an entry, and a
    # sheet checked against `sheet` could drop it
    record(sent_once, before=sha256(more), sent=sha256(more))
    put_final(sent_once, more)

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'changed there' in response.json()['detail']
    assert sent_once.sends == []


async def test_a_sheet_changed_in_nomad_during_the_send_is_not_overwritten(
    sent_once, more
):
    put_final(sent_once, more)
    files = sent_once.writer.elsewhere['data-upload']

    async def changed_meanwhile(client, lab_ids):
        files[BATCH_FILE] = b'changed in NOMAD'
        return []

    sent_once.lab_ids_in_use = changed_meanwhile

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'just now' in response.json()['detail']
    assert files[BATCH_FILE] == b'changed in NOMAD'


async def test_an_added_sample_with_a_taken_id_is_named(sent_once, more):
    # not the date or the batch name: the samples sent keep their IDs
    put_final(sent_once, more)
    sent_once.in_nomad = {'KIT_Synth_20250101_B1_0_3'}

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'give the added samples other IDs' in response.json()['detail']


async def test_a_record_nomad_did_not_store_sends_nothing(sent_once, more):
    put_final(sent_once, more)
    writer = sent_once.writer
    stored = writer.upload_raw_files

    async def lost(client, upload_id, files, directory=''):
        kept = dict(writer.files)
        await stored(client, upload_id, files, directory)
        writer.files = kept

    writer.upload_raw_files = lost

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert sent_once.sends == []


async def test_nothing_is_sent_again_without_a_record(sent_once, more):
    del sent_once.writer.files[SENT_FILE]
    put_final(sent_once, more)

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'not recorded' in response.json()['detail']


async def test_a_sample_gone_is_not_sent_again(sent_once, synthetic_xlsx):
    # its entry would stay in NOMAD beside the others
    put_final(sent_once, with_ids(synthetic_xlsx, IDS[0]))

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    detail = response.json()['detail']
    assert 'KIT_Synth_20250101_B1_0_2 is not in the sheet any more' in detail
    assert sent_once.sends == []


async def test_a_new_batch_name_is_not_sent_again(sent_once, synthetic_xlsx):
    # every sample kept, but a new one first: the parser would name the
    # batch after it and keep the old batch entry
    put_final(
        sent_once,
        with_ids(
            synthetic_xlsx,
            'KIT_Synth_20250101_B2_0_9',
            'KIT_Synth_20250101_B1_0_1',
            'KIT_Synth_20250101_B1_0_2',
        ),
    )

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'named after the first Nomad ID' in response.json()['detail']
    assert sent_once.sends == []


async def test_a_sheet_whose_upload_was_deleted_is_sent_anew(sent_once, more):
    sent_once.published = None  # the upload deleted in NOMAD
    put_final(sent_once, more)

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CREATED, response.text
    # a first send: every Nomad ID looked up, a new upload
    assert sent_once.asked_ids == [*IDS, 'KIT_Synth_20250101_B1_0_3']
    assert sent_once.sends == [(BATCH_FILE, more)]


async def test_a_sheet_deleted_in_nomad_is_named(sent_once, more):
    del sent_once.writer.elsewhere['data-upload'][BATCH_FILE]
    put_final(sent_once, more)

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'was deleted from its NOMAD upload' in response.json()['detail']


async def test_another_sheets_record_is_kept(sent_once, sheet, more):
    # several sheets of one upload: each its own destination
    records = json.loads(sent_once.writer.files[SENT_FILE])
    records['another sheet'] = {'file_name': 'other.xlsx', 'sent': 'h'}
    sent_once.writer.files[SENT_FILE] = json.dumps(records).encode()
    put_final(sent_once, more)

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CREATED, response.text
    records = json.loads(sent_once.writer.files[SENT_FILE])
    assert records['another sheet'] == {'file_name': 'other.xlsx', 'sent': 'h'}
    assert records[COLLECTION]['sent'] == sha256(more)


async def test_a_send_retried_after_a_failed_one(sent_once, sheet, more):
    record(sent_once, before=sha256(sheet), sent=sha256(more))  # it never arrived
    put_final(sent_once, more)

    response = await send(sent_once)

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert sent_once.writer.elsewhere['data-upload'] == {BATCH_FILE: more}
