"""Rejecting a proposed edit, by unticking it in a round: recorded with
what was proposed, never written, decided; ticked again on request;
gone when its update changes."""

import json
from datetime import datetime, timezone
from http import HTTPStatus

import pytest
from nomad_fakes import COLLECTION, UPLOAD, USERNAME, FakeServices, api, note

from sand.sheet_edit.session import CONFIRMATIONS_FILE, REJECTIONS_FILE, STATUS_FILE

pytestmark = pytest.mark.asyncio

READY = [
    {'key': 'k1', 'line': 'time 1000 → 1100', 'column': 'Time [s]'},
    {'key': 'k2', 'line': 'speed 3000 → 4000'},
]
TEXT = 'time 1 is 1100, speed 4000'


def put_status(services, phase='completed', reports=None):
    services.writer.files[STATUS_FILE] = json.dumps(
        {
            'job_id': 'job-0',
            'phase': phase,
            'collection_entry_id': COLLECTION,
            'updated_at': datetime.now(timezone.utc).isoformat(),
            'inputs': reports
            or [
                {
                    'input': 1,
                    'entry_id': 'n1',
                    'text': TEXT,
                    'ready': READY,
                    'confirmed': [],
                }
            ],
        }
    ).encode()


def record(entry_id) -> dict:
    """A stored rejection of this input."""
    return {
        'by': 'user',
        'at': '2026-11-12T10:00:00+00:00',
        'input': entry_id,
        'reason': None,
        'meant': '',
        'proposed': None,
    }


def rejections(services) -> dict:
    return json.loads(services.writer.files[REJECTIONS_FILE])


async def post(services, action, body):
    async with api(services) as client:
        return await client.post(
            f'/api/input-collections/{UPLOAD}/edits/{action}',
            params={'collection_entry_id': COLLECTION},
            json=body,
        )


async def untick(services, *keys, reason=None, meant=''):
    return await post(
        services,
        'round',
        {'reject': [{'key': k, 'reason': reason, 'meant': meant} for k in keys]},
    )


def put_confirmed(services, *keys):
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps(
        {
            k: {'by': 'user', 'at': '2026-11-12T10:00:00+00:00', 'input': 'n1'}
            for k in keys
        }
    ).encode()


async def report(services):
    async with api(services) as client:
        response = await client.get(
            f'/api/input-collections/{UPLOAD}/edit-status',
            params={'collection_entry_id': COLLECTION},
        )
    [only] = response.json()['inputs']
    return only


@pytest.fixture
def services() -> FakeServices:
    services = FakeServices()
    services.inputs = [note('n1', TEXT)]
    put_status(services)
    return services


async def test_a_rejection_keeps_the_edit_as_proposed_and_the_reason(services):
    response = await untick(services, 'k1', reason='value', meant=' 1200 s ')

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json() == {'rejected': ['k1']}
    record = rejections(services)['k1']
    assert record['by'] == USERNAME
    assert record['input'] == 'n1'
    assert record['reason'] == 'value'
    assert record['meant'] == '1200 s'
    assert record['proposed']['line'] == 'time 1000 → 1100'
    assert record['proposed']['text'] == TEXT
    # nothing the job reads
    assert CONFIRMATIONS_FILE not in services.writer.files


async def test_the_reason_is_optional(services):
    response = await untick(services, 'k1')

    assert response.status_code == HTTPStatus.OK, response.text
    assert rejections(services)['k1']['reason'] is None


async def test_a_rejected_edit_is_decided_and_shown(services):
    await untick(services, 'k1')

    shown = await report(services)

    assert shown['rejected'] == ['k1']
    assert shown['confirmed'] == []


async def test_a_rejected_key_keeps_its_first_record(services):
    await untick(services, 'k1', reason='value')
    await untick(services, 'k1', 'k2', reason='column')

    records = rejections(services)
    assert records['k1']['reason'] == 'value'
    assert records['k2']['reason'] == 'column'


async def test_a_confirmed_edit_cannot_be_rejected(services):
    put_confirmed(services, 'k1')

    response = await untick(services, 'k1', 'k2')

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == 'already confirmed: k1'
    assert REJECTIONS_FILE not in services.writer.files


async def test_a_rejected_edit_ticked_again_is_undecided(services):
    await untick(services, 'k1')

    response = await post(services, 'round', {'restore': ['k1']})

    assert response.status_code == HTTPStatus.OK, response.text
    assert rejections(services) == {}
    assert (await report(services))['rejected'] == []


async def test_only_a_ready_edit_of_the_last_job_can_be_rejected(services):
    response = await untick(services, 'k9')

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()['detail'] == 'not a ready edit of the last run: k9'


async def test_no_keys(services):
    response = await post(services, 'round', {})

    assert response.status_code == HTTPStatus.BAD_REQUEST


async def test_a_round_waits_for_the_running_job(services):
    put_status(services, 'interpreting')

    response = await untick(services, 'k1')

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == 'the updates are being read; wait for it'


async def test_a_damaged_rejections_file_is_never_overwritten(services):
    services.writer.files[REJECTIONS_FILE] = b'{not json'

    response = await untick(services, 'k1')

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'].startswith('rejections file damaged')
    assert services.writer.files[REJECTIONS_FILE] == b'{not json'
    # the page still shows the reports, with nothing rejected
    assert (await report(services))['rejected'] == []


async def test_a_rejection_holds_for_every_input_with_its_key(services):
    # the same words on the same sheet: one key, and nothing written
    # that would make the second input's key differ
    services.inputs = [note('n1', TEXT), note('n2', TEXT)]
    put_status(
        services,
        reports=[
            {'input': i, 'entry_id': e, 'text': TEXT, 'ready': READY, 'confirmed': []}
            for i, e in ((1, 'n1'), (2, 'n2'))
        ],
    )
    await untick(services, 'k1')

    async with api(services) as client:
        response = await client.get(
            f'/api/input-collections/{UPLOAD}/edit-status',
            params={'collection_entry_id': COLLECTION},
        )
    assert [r['rejected'] for r in response.json()['inputs']] == [['k1'], ['k1']]


async def test_rejecting_an_input_again_drops_its_lost_rejections(services):
    services.writer.files[REJECTIONS_FILE] = json.dumps(
        {
            'old': record('n1'),
            'other': record('n2'),
        }
    ).encode()

    await untick(services, 'k2')

    assert sorted(rejections(services)) == ['k2', 'other']


async def test_an_input_with_every_edit_decided_has_nothing_to_decide_again(services):
    # one confirmation lost to an earlier update's change, the edits now
    # all decided: nothing is waiting
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps(
        {'gone': {'by': 'user', 'at': '2026-11-12T10:00:00+00:00', 'input': 'n1'}}
    ).encode()
    await untick(services, 'k1', 'k2')

    assert (await report(services))['decide_again'] == 0


@pytest.mark.parametrize('change', ['revise', 'delete'])
async def test_revising_or_deleting_an_update_drops_its_rejections(services, change):
    services.inputs = [note('n1', TEXT), note('n2', 'speed 5000')]
    services.writer.files[REJECTIONS_FILE] = json.dumps(
        {
            'k1': record('n1'),
            'k7': record('n2'),
        }
    ).encode()

    async with api(services) as client:
        url = f'/api/input-collections/{UPLOAD}/inputs/n1'
        params = {'collection_entry_id': COLLECTION}
        if change == 'revise':
            response = await client.post(
                url + '/text', params=params, json={'text': 'time 1 is 1300'}
            )
        else:
            response = await client.delete(url, params=params)

    assert response.status_code in (HTTPStatus.OK, HTTPStatus.NO_CONTENT), response.text
    assert sorted(rejections(services)) == ['k7']


@pytest.mark.parametrize(
    'damage',
    [
        {'input': 'n1'},  # fields missing
        {**record('n1'), 'by': ''},
        {**record('n1'), 'at': '2026-11-12T10:00:00'},  # no timezone
        {**record('n1'), 'reason': 'typo'},
        {**record('n1'), 'meant': None},
        {**record('n1'), 'proposed': 'k1'},
        {**record('n1'), 'extra': 1},
    ],
)
async def test_a_partly_damaged_record_is_a_damaged_file(services, damage):
    stored = json.dumps({'k1': damage}).encode()
    services.writer.files[REJECTIONS_FILE] = stored

    response = await untick(services, 'k2')

    assert response.status_code == HTTPStatus.CONFLICT
    assert services.writer.files[REJECTIONS_FILE] == stored
    assert (await report(services))['rejected'] == []
    confirmed = await post(services, 'confirm', {'keys': ['k1', 'k2']})
    assert confirmed.status_code == HTTPStatus.CONFLICT


async def test_a_damaged_rejections_file_stops_a_revision_before_it_is_saved(services):
    services.writer.files[REJECTIONS_FILE] = b'[]'

    async with api(services) as client:
        response = await client.post(
            f'/api/input-collections/{UPLOAD}/inputs/n1/text',
            params={'collection_entry_id': COLLECTION},
            json={'text': 'time 1 is 1300'},
        )

    assert response.status_code == HTTPStatus.CONFLICT
    assert services.inputs[0].text == TEXT
