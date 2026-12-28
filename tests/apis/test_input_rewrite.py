"""A written update can be revised or deleted: its confirmations go,
the next job reads it and the updates after it again."""

import json
from http import HTTPStatus

import httpx
import pytest
from nomad_fakes import COLLECTION, UPLOAD, USER, FakeServices, api, nomad_down, note

from sand.services.inputs import CollectedInput, LiveTranscript
from sand.sheet_edit.session import CONFIRMATIONS_FILE, STATUS_FILE

pytestmark = pytest.mark.asyncio

READY = [{'key': 'k1', 'line': '...'}, {'key': 'k2', 'line': '...'}]


def put_status(services, reports, collection=COLLECTION):
    services.writer.files[STATUS_FILE] = json.dumps(
        {
            'job_id': 'job-0',
            'phase': 'completed',
            'collection_entry_id': collection,
            'updated_at': '2026-10-28T12:16:05+00:00',
            'inputs': reports,
        }
    ).encode()


def put_confirmations(services, records):
    """records: key -> input entry id"""
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps(
        {
            key: {'by': 'user', 'at': '2026-10-28T12:16:05+00:00', 'input': entry_id}
            for key, entry_id in records.items()
        }
    ).encode()


def confirmations(services):
    return json.loads(services.writer.files[CONFIRMATIONS_FILE])


async def revise(services, entry_id='n1', text='time 1 is 1100'):
    async with api(services) as client:
        return await client.post(
            f'/api/input-collections/{UPLOAD}/inputs/{entry_id}/text',
            params={'collection_entry_id': COLLECTION},
            json={'text': text},
        )


async def delete(services, entry_id='n1'):
    async with api(services) as client:
        return await client.delete(
            f'/api/input-collections/{UPLOAD}/inputs/{entry_id}',
            params={'collection_entry_id': COLLECTION},
        )


async def status(services):
    async with api(services) as client:
        response = await client.get(
            f'/api/input-collections/{UPLOAD}/edit-status',
            params={'collection_entry_id': COLLECTION},
        )
    assert response.status_code == HTTPStatus.OK
    return response.json()


@pytest.fixture
def services() -> FakeServices:
    services = FakeServices()
    services.inputs = [note('n1', 'time 1 is 1000'), note('n2', 'speed 4000')]
    put_status(
        services, [{'input': 1, 'entry_id': 'n1', 'ready': READY, 'confirmed': []}]
    )
    return services


async def test_a_written_update_can_be_revised_and_loses_its_confirmations(services):
    put_confirmations(services, {'k1': 'n1', 'k9': 'n2'})

    response = await revise(services)

    assert response.status_code == HTTPStatus.OK
    assert services.revised == [('n1', 'time 1 is 1100')]
    assert list(confirmations(services)) == ['k9']


async def test_a_written_update_can_be_deleted_and_loses_its_confirmations(services):
    put_confirmations(services, {'k1': 'n1', 'k9': 'n2'})

    response = await delete(services)

    assert response.status_code == HTTPStatus.NO_CONTENT
    assert services.removed == ['n1']
    assert list(confirmations(services)) == ['k9']


async def test_confirmations_stay_when_the_change_is_refused(services):
    # not this collection's input, an empty note (the fake does not refuse,
    # the service does)
    put_confirmations(services, {'k1': 'n1', 'k7': 'n7'})

    await revise(services, 'n7')
    await revise(services, 'n1', text='  ')
    await delete(services, 'n7')

    assert sorted(confirmations(services)) == ['k1', 'k7']


async def test_an_unconfirmed_update_leaves_the_file_alone(services):
    assert (await revise(services)).status_code == HTTPStatus.OK
    assert CONFIRMATIONS_FILE not in services.writer.files


async def test_a_damaged_confirmations_file_is_not_rewritten(services):
    services.writer.files[CONFIRMATIONS_FILE] = b'not json'

    response = await revise(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'].startswith('confirmations file damaged')
    assert services.writer.files[CONFIRMATIONS_FILE] == b'not json'
    # refused before anything changed
    assert services.revised == []
    assert (await delete(services)).status_code == HTTPStatus.CONFLICT
    assert services.removed == []


async def test_an_update_after_a_changed_one_is_to_decide_again(services):
    # n2 was confirmed as k5; n1 was revised since, so the sheet before n2
    # changed and its edit has a new key
    put_status(
        services,
        [
            {'input': 1, 'entry_id': 'n1', 'ready': READY, 'confirmed': []},
            {
                'input': 2,
                'entry_id': 'n2',
                'ready': [{'key': 'k6', 'line': '...'}],
                'confirmed': [],
            },
        ],
    )
    put_confirmations(services, {'k5': 'n2'})

    reports = (await status(services))['inputs']

    assert [r['decide_again'] for r in reports] == [0, 1]


async def test_an_update_that_lost_its_edit_is_told_too(services):
    # n1 changed and n2's edit is refused now
    put_status(
        services,
        [
            {
                'input': 2,
                'entry_id': 'n2',
                'ready': [],
                'confirmed': [],
                'not_applied': 1,
            }
        ],
    )
    put_confirmations(services, {'k5': 'n2'})

    (report,) = (await status(services))['inputs']

    assert report['decide_again'] == 1


async def test_an_update_the_sheet_already_holds_is_not_told(services):
    # n1 changed; n2's value is in the sheet already: nothing to do
    put_status(
        services,
        [{'input': 2, 'entry_id': 'n2', 'ready': [], 'confirmed': [], 'unchanged': 1}],
    )
    put_confirmations(services, {'k5': 'n2'})

    (report,) = (await status(services))['inputs']

    assert report['decide_again'] == 0


async def test_a_withdrawn_confirmation_waits_for_the_next_run(services):
    put_status(
        services, [{'input': 1, 'entry_id': 'n1', 'ready': READY, 'confirmed': ['k1']}]
    )
    put_confirmations(services, {'k1': 'n1'})

    assert (await revise(services)).status_code == HTTPStatus.OK
    (report,) = (await status(services))['inputs']

    assert report['confirmed'] == []
    assert report['unconfirmed_since'] == ['k1']


async def test_a_partly_confirmed_update_is_not_to_decide_again(services):
    put_confirmations(services, {'k1': 'n1'})

    (report,) = (await status(services))['inputs']

    assert report['confirmed'] == ['k1']
    assert report['decide_again'] == 0


async def test_the_inputs_list_says_which_are_applied(services):
    services.inputs = [
        note('n1', 'time 1 is 1000'),
        note('n2', 'speed 4000'),
        note('n3', 'speed 10 percent higher'),
    ]
    # n3's confirmation k5 matches none of its edits now
    put_status(
        services,
        [
            {'input': 1, 'entry_id': 'n1', 'ready': READY, 'confirmed': ['k1']},
            {'input': 3, 'entry_id': 'n3', 'ready': [{'key': 'k6'}], 'confirmed': []},
        ],
    )
    put_confirmations(services, {'k1': 'n1', 'k5': 'n3'})

    async with api(services) as client:
        response = await client.get(
            f'/api/input-collections/{UPLOAD}/inputs',
            params={'collection_entry_id': COLLECTION},
        )

    assert response.status_code == HTTPStatus.OK
    assert [(i['entry_id'], i['applied']) for i in response.json()['inputs']] == [
        ('n1', True),
        ('n2', False),
        ('n3', False),
    ]


async def test_a_held_confirmation_is_not_applied(services):
    """Finding T: confirmed, not written until the update above is
    decided."""
    services.inputs = [note('n1', 'time 1 is 1000'), note('n2', 'speed 4000')]
    put_status(
        services,
        [
            {'input': 1, 'entry_id': 'n1', 'ready': READY, 'confirmed': []},
            {
                'input': 2,
                'entry_id': 'n2',
                'ready': [{'key': 'k3'}],
                'confirmed': [],
                'held': ['k3'],
            },
        ],
    )
    put_confirmations(services, {'k3': 'n2'})

    async with api(services) as client:
        response = await client.get(
            f'/api/input-collections/{UPLOAD}/inputs',
            params={'collection_entry_id': COLLECTION},
        )

    assert [i['applied'] for i in response.json()['inputs']] == [False, False]


async def test_a_confirmation_is_its_own_inputs_when_two_share_a_key(services):
    # n1 and n2 say the same on the same sheet: one key, n2 confirmed
    same = [{'key': 'k1', 'line': '...'}]
    put_status(
        services,
        [
            {'input': 1, 'entry_id': 'n1', 'ready': same, 'confirmed': []},
            {'input': 2, 'entry_id': 'n2', 'ready': same, 'confirmed': []},
        ],
    )
    put_confirmations(services, {'k1': 'n2'})

    reports = (await status(services))['inputs']

    assert [r['confirmed_since'] for r in reports] == [[], ['k1']]


async def test_no_input_is_applied_by_another_collections_job(services):
    services.inputs = [note('n1', 'time 1 is 1000')]
    put_status(services, [], collection='collection-2')
    put_confirmations(services, {'k1': 'n1'})

    async with api(services) as client:
        response = await client.get(
            f'/api/input-collections/{UPLOAD}/inputs',
            params={'collection_entry_id': COLLECTION},
        )

    assert [i['applied'] for i in response.json()['inputs']] == [False]


async def test_an_update_is_not_revised_to_nothing(services):
    put_confirmations(services, {'k1': 'n1'})

    response = await revise(services, text='  ')

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json()['detail'] == 'an update cannot be empty; delete it instead'
    assert services.revised == []


async def test_a_recording_is_not_revised_while_it_is_transcribed(services):
    """The machine's text would replace the user's."""
    put_confirmations(services, {'k1': 'a1'})
    recording = CollectedInput(
        entry_id='a1',
        kind='audio',
        text='time 1 is 1000',
        label='',
        datetime=None,
        status='PENDING',
    )
    services.inputs = [recording]

    async with api(services) as client:
        listed = await client.get(
            f'/api/input-collections/{UPLOAD}/inputs',
            params={'collection_entry_id': COLLECTION},
        )
    assert [i['transcribing'] for i in listed.json()['inputs']] == [True]
    response = await revise(services, 'a1')
    assert response.status_code == HTTPStatus.CONFLICT
    assert 'being transcribed' in response.json()['detail']
    assert services.revised == []
    assert list(confirmations(services)) == ['k1']  # refused before anything changed

    recording.status = 'COMPLETED'
    assert (await revise(services, 'a1')).status_code == HTTPStatus.OK
    assert services.revised == [('a1', 'time 1 is 1100')]


async def test_new_notes_and_live_transcripts_say_whose_they_are(services):
    params = {'collection_entry_id': COLLECTION}
    async with api(services) as client:
        client._transport.app.state.deepgram_model = 'nova-3'
        added = await client.post(
            f'/api/input-collections/{UPLOAD}/notes',
            params=params,
            json={'text': 'anneal', 'label': ''},
        )
        for transcript in (
            ' spun coat ',
            'spun coat. Hey Sand, stop recording.',
            ' ',
            'Hey Sand, stop recording.',
        ):
            sent = await client.post(
                f'/api/input-collections/{UPLOAD}/audio',
                params=params,
                files={'file': ('rec.webm', b'AUDIO')},
                data={'transcript': transcript},
            )
            assert sent.status_code == HTTPStatus.OK, sent.text

    assert added.status_code == HTTPStatus.OK, added.text
    assert services.notes == [('anneal', USER, '')]
    assert [r.live for r in services.recordings] == [
        LiveTranscript(
            text='spun coat', model='deepgram/nova-3', by=USER, marked='spun coat'
        ),
        LiveTranscript(
            text='spun coat. Hey Sand, stop recording.',
            model='deepgram/nova-3',
            by=USER,
            marked='spun coat. «Hey Sand, stop recording.»',
        ),
        None,  # nothing heard: NOMAD transcribes it
        None,  # nothing but the stop command
    ]


async def test_a_recording_carries_the_assistants_log(services):
    params = {'collection_entry_id': COLLECTION}
    log = {
        'step_label': '',
        'heard': [{'at': 1.0, 'text': 'hi sand next step', 'pending': False}],
        'requests': [],
    }
    only_requests = {
        'step_label': '',
        'heard': [
            {'at': 1.0, 'text': 'Hi Sand.', 'pending': True},
            {'at': 2.0, 'text': 'go to step 5.', 'pending': True},
            {'at': 3.0, 'text': 'Hey Sand, stop recording.', 'pending': False},
        ],
        # decided after the piece (the reader's answer); `pieces` says which
        'requests': [
            {
                'at': 2.6,
                'words': 'go to step 5.',
                'taken': True,
                'pieces': [{'at': 2.0, 'text': 'go to step 5.'}],
            },
            # a log that is not as the page writes it marks nothing
            {'at': 2.7, 'words': 'x', 'taken': True, 'pieces': 5},
            {'at': 2.8, 'words': 'x', 'taken': True, 'pieces': [[1], None, 'a', 2.0]},
            {'at': 2.9, 'words': 'x', 'taken': True, 'pieces': [{'at': 'x'}]},
        ],
    }
    async with api(services) as client:
        client._transport.app.state.deepgram_model = 'nova-3'
        with_log = await client.post(
            f'/api/input-collections/{UPLOAD}/audio',
            params=params,
            files={'file': ('rec.webm', b'AUDIO')},
            data={'assistant': json.dumps(log)},
        )
        asked = await client.post(
            f'/api/input-collections/{UPLOAD}/audio',
            params=params,
            files={'file': ('rec.webm', b'AUDIO')},
            data={
                'assistant': json.dumps(only_requests),
                'transcript': 'Hi Sand. go to step 5. Hey Sand, stop recording.',
            },
        )
        without = await client.post(
            f'/api/input-collections/{UPLOAD}/audio',
            params=params,
            files={'file': ('rec.webm', b'AUDIO')},
        )
        broken = await client.post(
            f'/api/input-collections/{UPLOAD}/audio',
            params=params,
            files={'file': ('rec.webm', b'AUDIO')},
            data={'assistant': '[not json'},
        )

    assert (with_log.status_code, asked.status_code) == (HTTPStatus.OK, HTTPStatus.OK)
    assert without.status_code == HTTPStatus.OK
    assert broken.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert [r.filename for r in services.recordings] == [
        'rec.webm',
        'rec.webm',
        'rec.webm',
    ]  # not the broken one
    # said to sand only, yet kept: the user sees what was asked
    assert services.recordings[1].live.marked == (
        '«Hi Sand. go to step 5.» «Hey Sand, stop recording.»'
    )
    event, _ = [
        json.loads(content)
        for name, content in sorted(services.writer.files.items())
        if name.startswith('sheet_edit/event-assistant-')
    ]
    assert (event['kind'], event['input'], event['user_id']) == (
        'assistant',
        'a1',
        USER,
    )
    assert (event['heard'], event['requests']) == (log['heard'], [])


@pytest.mark.parametrize(
    'failure',
    [nomad_down('upload_raw_file'), httpx.ReadTimeout('NOMAD did not answer')],
    ids=['refused', 'timed out'],
)
async def test_a_log_that_cannot_be_stored_does_not_fail_the_recording(
    services, failure
):
    services.writer.failure = failure  # the event write fails, the recording is in
    async with api(services) as client:
        client._transport.app.state.deepgram_model = 'nova-3'
        sent = await client.post(
            f'/api/input-collections/{UPLOAD}/audio',
            params={'collection_entry_id': COLLECTION},
            files={'file': ('rec.webm', b'AUDIO')},
            data={
                'assistant': json.dumps(
                    {'heard': [{'at': 1.0, 'text': 'hi sand'}], 'requests': []}
                )
            },
        )

    # an error would make the browser retry, and store the recording twice
    assert sent.status_code == HTTPStatus.OK, sent.text
    assert len(services.recordings) == 1
    assert not [
        n for n in services.writer.files if n.startswith('sheet_edit/event-assistant-')
    ]
