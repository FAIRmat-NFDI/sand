"""POST /input-collections/{upload}/feedback against a fake NOMAD."""

import json
from http import HTTPStatus

import pytest
from nomad_fakes import (
    COLLECTION,
    UPLOAD,
    USERNAME,
    FakeServices,
    api,
    nomad_down,
    note,
)

from sand.feedback import FEEDBACK_DIR
from sand.sheet_edit.session import CONFIRMATIONS_FILE, STATUS_FILE

pytestmark = pytest.mark.asyncio


@pytest.fixture
def services() -> FakeServices:
    return FakeServices(inputs=[note('n1', 'speed is 4000 for samples 1 to 3')])


async def send(services, **body):
    async with api(services) as client:
        return await client.post(
            f'/api/input-collections/{UPLOAD}/feedback',
            params={'collection_entry_id': COLLECTION},
            json={'what_wrong': 'sample 3 kept the old speed', **body},
        )


def stored(services, response) -> dict:
    return json.loads(services.writer.files[response.json()['file']])


async def test_a_report_is_stored_beside_the_sheet_with_what_the_user_saw(services):
    status = {'phase': 'completed', 'collection_entry_id': COLLECTION}
    services.writer.files[STATUS_FILE] = json.dumps(status).encode()
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps({'k1': {}}).encode()

    response = await send(
        services, expected='4000 for all three', recent_errors=['10:15:02 GET x 502']
    )

    assert response.status_code == HTTPStatus.CREATED, response.text
    file = response.json()['file']
    assert file.startswith(FEEDBACK_DIR + '/report_')
    report = stored(services, response)
    assert report['what_wrong'] == 'sample 3 kept the old speed'
    assert report['expected'] == '4000 for all three'
    assert report['by'] == USERNAME
    assert report['status'] == 'new'
    assert report['sheet'] == {
        'upload_id': UPLOAD,
        'collection_entry_id': COLLECTION,
        'name': 'batch 7',
    }
    assert [i['text'] for i in report['context']['inputs']] == [
        'speed is 4000 for samples 1 to 3'
    ]
    assert report['context']['edit_status'] == status
    assert report['context']['confirmations'] == {'k1': {}}
    assert report['context']['error'] is None
    assert report['client']['recent_errors'] == ['10:15:02 GET x 502']


async def test_a_report_is_kept_when_the_sheet_cannot_be_read(services):
    async def broken(*args):
        raise nomad_down('collect_inputs')

    services.collect_inputs = broken

    response = await send(services)

    assert response.status_code == HTTPStatus.CREATED, response.text
    report = stored(services, response)
    assert report['what_wrong'] == 'sample 3 kept the old speed'
    assert 'NOMAD is down' in report['context']['error']
    assert report['context']['inputs'] == []


async def test_another_collections_edit_status_is_left_out(services):
    services.writer.files[STATUS_FILE] = json.dumps(
        {'phase': 'completed', 'collection_entry_id': 'collection-2'}
    ).encode()

    response = await send(services)

    assert stored(services, response)['context']['edit_status'] is None


async def test_two_reports_do_not_overwrite_each_other(services):
    first = await send(services)
    second = await send(services, what_wrong='and again')

    assert first.json()['file'] != second.json()['file']


async def test_an_empty_report_is_refused(services):
    response = await send(services, what_wrong='')

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert services.writer.files == {}


async def test_an_oversized_error_line_is_refused(services):
    response = await send(services, recent_errors=['x' * 1001])

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert services.writer.files == {}


async def test_a_failed_write_is_reported(services):
    services.writer.failing = True

    response = await send(services)

    assert response.status_code == HTTPStatus.BAD_GATEWAY


# --- a proposed edit reported wrong (#172) -----------------------------------------

EDIT = {'key': 'k1', 'line': 'Spin Coating · Rotation speed [rpm]: 3000 → 4000'}


def put_edit_status(services):
    status = {
        'phase': 'completed',
        'collection_entry_id': COLLECTION,
        'inputs': [
            {'input': 1, 'entry_id': 'n1', 'text': 'speed is 4000', 'ready': [EDIT]}
        ],
    }
    services.writer.files[STATUS_FILE] = json.dumps(status).encode()


async def test_an_edit_report_holds_the_edit_as_proposed_and_its_words(services):
    put_edit_status(services)

    response = await send(
        services,
        what_wrong='',
        expected='step 3, not step 2',
        edit={'key': 'k1', 'reason': 'column'},
    )

    assert response.status_code == HTTPStatus.CREATED, response.text
    report = stored(services, response)
    assert report['kind'] == 'edit'
    assert report['expected'] == 'step 3, not step 2'
    assert report['edit'] == {
        'key': 'k1',
        'reason': 'column',
        'confirmed': False,
        'proposed': {'input': 1, 'entry_id': 'n1', 'text': 'speed is 4000', **EDIT},
    }
    # a report, not a decision: the sheet's files are as they were
    assert set(services.writer.files) == {STATUS_FILE, response.json()['file']}


async def test_an_edit_report_says_whether_the_edit_was_written(services):
    put_edit_status(services)
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps({'k1': {}}).encode()

    response = await send(services, edit={'key': 'k1', 'reason': 'value'})

    assert stored(services, response)['edit']['confirmed'] is True


async def test_an_edit_no_longer_in_the_status_is_still_reported(services):
    response = await send(services, edit={'key': 'gone', 'reason': 'other'})

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert stored(services, response)['edit']['proposed'] is None


async def test_a_page_report_is_of_kind_page(services):
    response = await send(services)

    report = stored(services, response)
    assert report['kind'] == 'page'
    assert report['edit'] is None


async def test_an_unknown_reason_is_refused(services):
    response = await send(services, edit={'key': 'k1', 'reason': 'boring'})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
