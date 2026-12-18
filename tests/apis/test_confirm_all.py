"""Confirm all (#208): every undecided edit at once, once every update is
read and nothing changed since; Reset all takes every decision back.
Never an update a decision above changed the sheet of, until the next
run read it again."""

import json
from datetime import datetime, timezone
from http import HTTPStatus

import pytest
from nomad_fakes import COLLECTION, UPLOAD, FakeServices, api, note

from sand.sheet_edit.session import (
    CACHE_FILE,
    CHANGELOG_FILE,
    CONFIRMATIONS_FILE,
    FINAL_FILE,
    ORIGINAL_FILE,
    REJECTIONS_FILE,
    STATUS_FILE,
)

pytestmark = pytest.mark.asyncio

TEXTS = {'n1': 'time 1 is 1100', 'n2': 'speed 4000', 'n3': 'anneal 120'}


def report(number, entry_id, *keys, **fields):
    return {
        'input': number,
        'entry_id': entry_id,
        'text': TEXTS[entry_id],
        'ready': [{'key': key, 'line': '...'} for key in keys],
        'confirmed': [],
        **fields,
    }


def put_status(services, *reports, phase='completed'):
    services.writer.files[STATUS_FILE] = json.dumps(
        {
            'job_id': 'job-0',
            'phase': phase,
            'collection_entry_id': COLLECTION,
            'updated_at': datetime.now(timezone.utc).isoformat(),
            'inputs': list(reports),
        }
    ).encode()


def put_confirmed(services, **keys):
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps(
        {
            key: {'by': 'user', 'at': '2026-11-13T10:00:00+00:00', 'input': entry_id}
            for key, entry_id in keys.items()
        }
    ).encode()


async def post(services, action, body):
    async with api(services) as client:
        return await client.post(
            f'/api/input-collections/{UPLOAD}/edits/{action}',
            params={'collection_entry_id': COLLECTION},
            json=body,
        )


async def confirm_all(services, keys):
    return await post(services, 'confirm', {'keys': keys})


async def untick(services, *keys):
    return await post(services, 'round', {'reject': [{'key': k} for k in keys]})


def put_rejected(services, **keys):
    services.writer.files[REJECTIONS_FILE] = json.dumps(
        {
            key: {
                'by': 'user',
                'at': '2026-11-13T10:00:00+00:00',
                'input': entry_id,
                'reason': None,
                'meant': '',
                'proposed': None,
            }
            for key, entry_id in keys.items()
        }
    ).encode()


@pytest.fixture
def services() -> FakeServices:
    services = FakeServices()
    services.inputs = [note(e, t) for e, t in TEXTS.items()]
    put_status(
        services,
        report(1, 'n1', 'a1', 'a2'),
        report(2, 'n2', 'b1'),
        report(3, 'n3', 'c1'),
    )
    return services


ALL = ['a1', 'a2', 'b1', 'c1']


async def test_confirm_all_confirms_every_undecided_edit_at_once(services):
    response = await confirm_all(services, ALL)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json()['confirmed'] == ALL


async def test_confirm_all_is_all_or_nothing(services):
    response = await confirm_all(services, ['a1', 'b1'])

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == (
        'the edits changed since they were shown; look at them again'
    )
    assert CONFIRMATIONS_FILE not in services.writer.files


async def test_confirm_all_waits_for_the_updates_below_an_untick(services):
    """An untick changes what the updates below show: they are read
    again before anything is confirmed."""
    assert (await untick(services, 'a2')).status_code == HTTPStatus.OK

    response = await confirm_all(services, ['a1', 'b1', 'c1'])

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'read again first' in response.json()['detail']


async def test_confirm_all_waits_for_an_update_not_read_yet(services):
    services.inputs = [*services.inputs, note('n4', 'speed 2000')]

    response = await confirm_all(services, ALL)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == 'an update is not read yet; wait for it'


async def test_confirm_all_waits_for_a_running_job(services):
    put_status(services, report(1, 'n1', 'a1'), phase='interpreting')

    response = await confirm_all(services, ['a1'])

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == (
        'the updates are being read; confirm when it has finished'
    )


async def test_an_untick_in_a_run_from_before_reports_knew_them_waits(services):
    """Such a report knew no rejections: a new one is since the run, and
    the updates below are confirmed after the run."""
    await untick(services, 'a1', 'a2')

    assert (
        await confirm_all(services, ['b1', 'c1'])
    ).status_code == HTTPStatus.CONFLICT
    first = (await edits(services))[0]
    assert sorted(first['rejected_since']) == ['a1', 'a2']


@pytest.mark.parametrize('change', ['revise', 'delete'])
async def test_an_update_below_a_changed_one_waits_for_the_next_run(services, change):
    if change == 'revise':
        services.inputs = [note('n1', 'time 1 is 1200'), *services.inputs[1:]]
    else:
        services.inputs = services.inputs[1:]

    response = await confirm_all(services, ALL if change == 'revise' else ['b1', 'c1'])

    assert response.status_code == HTTPStatus.CONFLICT


async def test_a_lost_decision_is_told_with_the_update(services):
    """A decision above changed what update 2 shows: its rejection there
    matches none of its edits now."""
    put_status(services, report(1, 'n1', 'a1', confirmed=['a1']), report(2, 'n2', 'b2'))
    put_confirmed(services, a1='n1')
    put_rejected(services, b1='n2')

    _, second = await edits(services)
    assert second['decide_again'] == 1


async def edits(services) -> list[dict]:
    async with api(services) as client:
        response = await client.get(
            f'/api/input-collections/{UPLOAD}/edit-status',
            params={'collection_entry_id': COLLECTION},
        )
    return response.json()['inputs']


async def test_a_held_edit_is_decided_and_waits_for_no_write(services):
    # update 2 was confirmed, then update 1 reworded: read on a preview
    # with update 1's edit, it is held until update 1 is decided
    put_status(
        services,
        report(1, 'n1', 'a1', rejected=[]),
        report(2, 'n2', 'b1', held=['b1'], rejected=[]),
        report(3, 'n3', rejected=[]),
    )
    put_confirmed(services, b1='n2')

    _, second, _ = await edits(services)
    assert (second['confirmed'], second['held']) == (['b1'], ['b1'])
    assert second['confirmed_since'] == []  # no job is started for it
    assert (await confirm_all(services, ['a1'])).status_code == HTTPStatus.OK
    assert (await edits(services))[0]['confirmed_since'] == ['a1']


async def test_a_rejection_ticked_again_holds_back_the_updates_below(services):
    put_status(services, report(1, 'n1', 'a1', rejected=['a1']), report(2, 'n2', 'b1'))
    put_rejected(services, a1='n1')

    restored = await post(services, 'round', {'restore': ['a1']})

    assert restored.status_code == HTTPStatus.OK, restored.text
    first, _ = await edits(services)
    assert (first['rejected'], first['unrejected_since']) == ([], ['a1'])
    # update 2 was read without a1: read again before it is confirmed
    assert (
        await confirm_all(services, ['a1', 'b1'])
    ).status_code == HTTPStatus.CONFLICT


async def reset(services):
    async with api(services) as client:
        return await client.post(
            f'/api/input-collections/{UPLOAD}/edits/reset',
            params={'collection_entry_id': COLLECTION},
        )


async def test_reset_takes_back_every_decision(services):
    put_confirmed(services, a1='n1')
    put_rejected(services, a2='n1')

    kept = {
        name: b'kept'
        for name in (ORIGINAL_FILE, CACHE_FILE, FINAL_FILE, CHANGELOG_FILE)
    }
    services.writer.files.update(kept)
    status = services.writer.files[STATUS_FILE]

    response = await reset(services)

    assert response.status_code == HTTPStatus.NO_CONTENT, response.text
    # absent is none (#203); the rejections emptied until a log keeps them
    assert CONFIRMATIONS_FILE not in services.writer.files
    assert json.loads(services.writer.files[REJECTIONS_FILE]) == {}
    # the next job rewrites the sheet, its changelog and the status
    assert {name: services.writer.files[name] for name in kept} == kept
    assert services.writer.files[STATUS_FILE] == status


async def test_an_empty_decision_file_is_deleted_too(services):
    services.writer.files[CONFIRMATIONS_FILE] = b'{}'

    assert (await reset(services)).status_code == HTTPStatus.NO_CONTENT
    assert CONFIRMATIONS_FILE not in services.writer.files


async def test_a_reset_with_nothing_to_reset_changes_nothing(services):
    services.writer.writes_allowed = 0  # any write or delete fails

    assert (await reset(services)).status_code == HTTPStatus.NO_CONTENT


async def test_reset_with_a_damaged_file_changes_nothing(services):
    put_confirmed(services, a1='n1')
    confirmations = services.writer.files[CONFIRMATIONS_FILE]
    services.writer.files[REJECTIONS_FILE] = b'not json'

    response = await reset(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'rejections file damaged' in response.json()['detail']
    assert services.writer.files[CONFIRMATIONS_FILE] == confirmations


async def test_decisions_are_taken_back_between_runs(services):
    put_confirmed(services, a1='n1')
    put_status(services, report(1, 'n1', 'a1', 'a2'), phase='interpreting')

    response = await reset(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == 'the updates are being read; wait for it'


async def test_a_shared_key_confirmed_by_one_input_is_not_its_rejection(services):
    """Two updates of the same words share a key: one confirmed it, the
    other rejected it. The run lists the key as rejected for both."""
    put_status(
        services,
        report(1, 'n1', 'k1', confirmed=['k1'], rejected=['k1']),
        report(2, 'n2', 'k1', rejected=['k1']),
    )
    put_confirmed(services, k1='n1')
    put_rejected(services, k1='n2')

    first, second = await edits(services)
    assert first['unrejected_since'] == []
    assert (second['rejected'], second['rejected_since']) == (['k1'], [])


async def test_a_damaged_rejections_file_keeps_the_runs_rejections(services):
    put_status(
        services,
        report(1, 'n1', 'a1', rejected=['a1']),
        report(2, 'n2', 'b1', rejected=[]),
    )
    services.writer.files[REJECTIONS_FILE] = b'not json'

    first, second = await edits(services)
    assert first['rejected'] == ['a1']
    assert (first['rejected_since'], first['unrejected_since']) == ([], [])
    assert second['rejected'] == []
