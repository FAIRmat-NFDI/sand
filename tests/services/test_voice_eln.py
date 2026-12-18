import asyncio
import json
from datetime import datetime
from http import HTTPStatus

import httpx
import pytest
from nomad.utils import generate_entry_id
from nomad_http_fake import (
    SAND_COLLECTION_ID,
    UPLOAD_ID,
    USER_ID,
    FakeNomad,
    fake_with_collection,
    new_service,
    open_client,
)

from sand.services import voice_eln
from sand.services.nomad_api import (
    NomadAPIError,
    NomadAuthError,
    entry_ref,
    upload_id_from_ref,
)
from sand.services.voice_eln import (
    AUDIO_INPUT_M_DEF,
    EXPERIMENT_MAINFILE,
    WRITTEN_NOTE_M_DEF,
    AudioUpload,
    LiveTranscript,
    normalize_audio_filename,
)


@pytest.mark.asyncio
async def test_create_writes_only_the_collection():
    fake = FakeNomad()

    async with open_client(fake) as client:
        await new_service().create_input_collection(client, 'scratch')

    collection = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert 'notes' not in collection
    assert list(fake.raw_files) == [EXPERIMENT_MAINFILE]


@pytest.mark.asyncio
async def test_add_audio_without_collection_stores_no_file():
    # fail before storing the audio: an orphaned file could never be
    # referenced, and retries would deposit more copies
    fake = FakeNomad()

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await new_service().add_audio(
                client,
                UPLOAD_ID,
                AudioUpload(audio=b'AUDIO', filename='rec.m4a'),
                collection_entry_id=SAND_COLLECTION_ID,
            )

    assert excinfo.value.status_code == HTTPStatus.NOT_FOUND
    assert fake.raw_files == {}


@pytest.mark.asyncio
async def test_add_note_writes_labeled_note_and_references_it():
    fake = FakeNomad()

    async with open_client(fake) as client:
        service = new_service()
        await service.create_input_collection(client, 'perov_B1_a')
        result = await service.add_written_note(
            client,
            UPLOAD_ID,
            'spun coat at 2000 rpm',
            by=USER_ID,
            collection_entry_id=SAND_COLLECTION_ID,
            label='spin coating',
        )

    note_files = [n for n in fake.raw_files if n.startswith('note_')]
    assert len(note_files) == 1
    note = fake.archive(note_files[0])['data']
    assert note['text'] == 'spun coat at 2000 rpm'
    (version,) = note['text_versions']
    assert (version['text'], version['source'], version['by']) == (
        'spun coat at 2000 rpm',
        'user',
        USER_ID,
    )
    assert note['label'] == 'spin coating'
    assert result.entry_id == generate_entry_id(UPLOAD_ID, note_files[0])
    collection = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert collection['notes'] == [entry_ref(UPLOAD_ID, result.entry_id)]


@pytest.mark.asyncio
async def test_append_writes_back_nested_mainfile():
    # PUT raw takes the directory in the URL and a bare basename in
    # file_name; a nested mainfile must be split, not passed verbatim
    fake = FakeNomad(query_results=[{'mainfile': 'exp/my_collection.archive.json'}])
    fake.raw_files['exp/my_collection.archive.json'] = json.dumps(
        {'data': {'m_def': 'x', 'name': 'manual'}}
    ).encode()

    async with open_client(fake) as client:
        result = await new_service().add_written_note(
            client, UPLOAD_ID, 'a step', by=USER_ID, collection_entry_id='e-nested'
        )

    collection = fake.archive('exp/my_collection.archive.json')['data']
    assert collection['notes'] == [entry_ref(UPLOAD_ID, result.entry_id)]


@pytest.mark.asyncio
async def test_append_handles_null_refs_field():
    # NOMAD deserializes explicit nulls (its "unset" value); appending to
    # a collection with '"notes": null' must not crash with a TypeError
    fake = FakeNomad()
    fake.raw_files[EXPERIMENT_MAINFILE] = json.dumps(
        {'data': {'m_def': 'x', 'name': 'n', 'notes': None}}
    ).encode()

    async with open_client(fake) as client:
        result = await new_service().add_written_note(
            client,
            UPLOAD_ID,
            'a step',
            by=USER_ID,
            collection_entry_id=SAND_COLLECTION_ID,
        )

    collection = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert collection['notes'] == [entry_ref(UPLOAD_ID, result.entry_id)]


@pytest.mark.asyncio
async def test_append_rejects_collection_without_data_section():
    fake = FakeNomad()
    fake.raw_files[EXPERIMENT_MAINFILE] = json.dumps({'data': [1, 2]}).encode()

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError, match='no data section'):
            await new_service().add_written_note(
                client,
                UPLOAD_ID,
                'a step',
                by=USER_ID,
                collection_entry_id=SAND_COLLECTION_ID,
            )


@pytest.mark.asyncio
async def test_list_input_collections_returns_summaries():
    fake = FakeNomad(
        query_results=[
            {
                'upload_id': UPLOAD_ID,
                'entry_id': 'e-1',
                'entry_name': 'perov_B1_a',
                'entry_create_time': '2026-11-02T09:30:00+00:00',
            },
            {'upload_id': UPLOAD_ID, 'entry_id': 'e-0'},
        ]
    )

    async with open_client(fake) as client:
        experiments = await new_service().list_input_collections(client)

    assert [e.entry_id for e in experiments] == ['e-1', 'e-0']
    assert experiments[0].upload_id == UPLOAD_ID
    assert experiments[0].entry_id == 'e-1'
    assert experiments[0].name == 'perov_B1_a'
    assert experiments[0].created == '2026-11-02T09:30:00+00:00'
    # an entry without a name or time (an old one) still lists
    assert (experiments[1].name, experiments[1].created) == ('', None)


@pytest.mark.asyncio
async def test_write_waits_for_processing_and_sends_body_once():
    # the first PUT triggers processing; the service polls the upload's
    # process_running state and PUTs each file exactly once (no re-sending
    # the body against NOMAD's processing lock)
    fake = FakeNomad(processing_polls=2)

    async with open_client(fake) as client:
        service = new_service()
        result = await service.create_input_collection(client, 'perov_B1_a')
        note = await service.add_written_note(
            client,
            UPLOAD_ID,
            'a step',
            by=USER_ID,
            collection_entry_id=SAND_COLLECTION_ID,
        )

    assert result.upload_id == UPLOAD_ID
    assert EXPERIMENT_MAINFILE in fake.raw_files
    assert note.entry_id
    files_written = 3  # collection, note, collection append
    assert fake.put_attempts == files_written


@pytest.mark.asyncio
async def test_a_read_without_wait_ignores_processing():
    # a download of a file written long ago must not wait out processing
    # that other writes set off: no status poll, the bytes at once
    polls_left = 10
    fake = FakeNomad(processing_polls=polls_left)
    fake.raw_files['sheet_edit/uploaded.xlsx.origin'] = b'xlsx'
    fake.raw_files[EXPERIMENT_MAINFILE] = json.dumps(
        {'data': {'name': 'batch 7', 'description': 'batch 7.xlsx'}}
    ).encode()

    async with open_client(fake) as client:
        service = new_service()
        sheet = await service.writer.read_raw_file(
            client, UPLOAD_ID, 'sheet_edit/uploaded.xlsx.origin', wait=False
        )
        description = await service.input_collection_description(
            client, UPLOAD_ID, SAND_COLLECTION_ID, wait=False
        )

    assert sheet == b'xlsx'
    assert description == 'batch 7.xlsx'
    assert fake.processing_polls == polls_left  # never asked


@pytest.mark.asyncio
async def test_write_retries_when_processing_starts_after_the_idle_check():
    # the check-then-PUT race: NOMAD rejects the PUT although the upload
    # looked idle; the service re-checks the status and retries
    fake = FakeNomad(blocked_writes=1)

    async with open_client(fake) as client:
        await new_service().create_input_collection(client, 'x')

    assert EXPERIMENT_MAINFILE in fake.raw_files


@pytest.mark.asyncio
async def test_write_to_unknown_upload_raises_not_found():
    fake = FakeNomad(upload_exists=False)

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await new_service().add_written_note(
                client,
                UPLOAD_ID,
                'a step',
                by=USER_ID,
                collection_entry_id=SAND_COLLECTION_ID,
            )

    assert excinfo.value.status_code == HTTPStatus.NOT_FOUND
    assert fake.raw_files == {}


@pytest.mark.asyncio
async def test_collection_entry_id_resolves_sand_mainfile_without_index():
    # sand's own experiments resolve deterministically, so adding to a
    # just-created (not yet indexed) experiment works with an entry id
    fake = FakeNomad()

    async with open_client(fake) as client:
        service = new_service()
        created = await service.create_input_collection(client, 'perov_B1_a')
        result = await service.add_written_note(
            client,
            UPLOAD_ID,
            'a step',
            by=USER_ID,
            collection_entry_id=created.entry_id,
        )

    collection = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert collection['notes'] == [entry_ref(UPLOAD_ID, result.entry_id)]


@pytest.mark.asyncio
async def test_collection_entry_id_resolves_foreign_mainfile_by_query():
    # two collections in one upload: the entry id pins the chosen one
    # instead of falling back to the oldest
    fake = FakeNomad(query_results=[{'mainfile': 'second.archive.json'}])
    fake.raw_files['second.archive.json'] = json.dumps(
        {'data': {'m_def': 'x', 'name': 'second'}}
    ).encode()

    async with open_client(fake) as client:
        result = await new_service().add_written_note(
            client, UPLOAD_ID, 'a step', by=USER_ID, collection_entry_id='e-second'
        )

    collection = fake.archive('second.archive.json')['data']
    assert collection['notes'] == [entry_ref(UPLOAD_ID, result.entry_id)]


@pytest.mark.asyncio
async def test_unknown_collection_entry_id_raises_not_found():
    fake = FakeNomad(query_results=[])

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await new_service().add_audio(
                client,
                UPLOAD_ID,
                AudioUpload(audio=b'AUDIO', filename='rec.m4a'),
                collection_entry_id='e-gone',
            )

    assert excinfo.value.status_code == HTTPStatus.NOT_FOUND
    assert fake.raw_files == {}


@pytest.mark.asyncio
async def test_write_to_published_upload_is_rejected():
    fake = FakeNomad(published=True)

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError, match='published'):
            await new_service().add_written_note(
                client,
                UPLOAD_ID,
                'a step',
                by=USER_ID,
                collection_entry_id=SAND_COLLECTION_ID,
            )

    assert fake.raw_files == {}


@pytest.mark.asyncio
async def test_invalid_token_raises_auth_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={'detail': 'unauthorized'})

    async with open_client(handler) as client:
        with pytest.raises(NomadAuthError):
            await new_service().create_input_collection(client, 'x')


def test_build_client_sends_bearer_token():
    client = new_service().build_client('tok-1')
    assert client.headers['Authorization'] == 'Bearer tok-1'


def test_normalize_audio_filename():
    # Safari's MediaRecorder output is MPEG-4 audio: store it as .m4a so
    # the voice-eln parser matches it
    assert normalize_audio_filename('recording.mp4') == 'recording.m4a'
    assert normalize_audio_filename('REC.M4A') == 'REC.m4a'
    assert normalize_audio_filename('a.webm') == 'a.webm'
    assert normalize_audio_filename('notes.txt') is None
    assert normalize_audio_filename('no_extension') is None


def _fake_with_inputs(audio: dict, note: dict) -> FakeNomad:
    """An experiment whose collection references one audio and one note;
    entry 'x1' exists in the upload but is not an input of it."""
    fake = FakeNomad()
    fake.raw_files[EXPERIMENT_MAINFILE] = json.dumps(
        {
            'data': {
                'audios': [entry_ref(UPLOAD_ID, 'a1')],
                'notes': [entry_ref(UPLOAD_ID, 'n1')],
            }
        }
    ).encode()
    for entry_id, data in (
        ('a1', {'m_def': AUDIO_INPUT_M_DEF, **audio}),
        ('n1', {'m_def': WRITTEN_NOTE_M_DEF, **note}),
        ('x1', {'m_def': WRITTEN_NOTE_M_DEF, 'text': 'elsewhere'}),
    ):
        fake.entries[entry_id] = f'{entry_id}.archive.json'
        fake.raw_files[f'{entry_id}.archive.json'] = json.dumps({'data': data}).encode()
    return fake


HEARD = {'text': 'spun coat', 'source': 'whisper-large-v3', 'by': USER_ID}


def _versions(fake: FakeNomad, entry_id: str) -> list[tuple]:
    data = fake.archive(f'{entry_id}.archive.json')['data']
    # the rule voice-eln reads by: the last version is the current text
    assert data['text'] == data['text_versions'][-1]['text']
    return [(v['source'], v.get('by'), v['text']) for v in data['text_versions']]


@pytest.mark.asyncio
async def test_collect_inputs_reads_the_current_text_and_orders_by_time():
    edit = {'text': 'spin coated', 'source': 'user', 'by': USER_ID}
    fake = _fake_with_inputs(
        audio={
            'text': 'spin coated',
            'text_versions': [HEARD, edit],
            'transcription_status': 'COMPLETED',
            'datetime': '2026-09-22T10:00:00+00:00',
        },
        note={'text': 'a note', 'datetime': '2026-09-22T09:00:00+00:00'},
    )

    async with open_client(fake) as client:
        inputs = await new_service().collect_inputs(
            client, UPLOAD_ID, SAND_COLLECTION_ID
        )

    assert [i.entry_id for i in inputs] == ['n1', 'a1']
    note, audio = inputs
    assert (audio.text, audio.corrected, audio.status) == (
        'spin coated',
        True,
        'COMPLETED',
    )
    assert (note.text, note.corrected, note.status) == ('a note', False, None)


@pytest.mark.parametrize(
    ('audio', 'text', 'transcribing'),
    [
        ({}, None, True),  # just uploaded
        ({'transcription_status': 'PENDING'}, None, True),
        ({'transcription_status': 'FAILED'}, None, False),
        ({'transcription_status': 'COMPLETED', 'text': ''}, None, False),
        ({'transcription_status': 'COMPLETED', 'text': 'spun'}, 'spun', False),
        # Re-transcribe was pressed in NOMAD
        ({'transcription_status': 'PENDING', 'text': 'spun'}, 'spun', True),
    ],
)
@pytest.mark.asyncio
async def test_collect_inputs_tells_whether_a_text_is_to_come(
    audio, text, transcribing
):
    versions = [HEARD] if 'text' in audio else []
    fake = _fake_with_inputs({**audio, 'text_versions': versions}, {'text': 'a note'})

    async with open_client(fake) as client:
        inputs = await new_service().collect_inputs(
            client, UPLOAD_ID, SAND_COLLECTION_ID
        )

    found = {i.kind: i for i in inputs}
    assert (found['audio'].text, found['audio'].transcribing) == (text, transcribing)
    assert not found['audio'].corrected
    assert not found['note'].transcribing


@pytest.mark.parametrize(
    ('said', 'source', 'text'),
    [
        ('Spun coat. Hey Sand, stop recording.', 'whisper-large-v3', 'Spun coat.'),
        ('Hey Sand, stop recording.', 'whisper-large-v3', None),
        # the words a person wrote stay as they are
        ('say hey sand stop recording', 'user', 'say hey sand stop recording'),
    ],
)
@pytest.mark.asyncio
async def test_collect_inputs_leaves_out_the_spoken_stop_command(said, source, text):
    fake = _fake_with_inputs(
        audio={
            'text': said,
            'text_versions': [{'text': said, 'source': source}],
            'transcription_status': 'COMPLETED',
        },
        note={'text': 'say hey sand stop recording'},
    )

    async with open_client(fake) as client:
        inputs = await new_service().collect_inputs(
            client, UPLOAD_ID, SAND_COLLECTION_ID
        )

    texts = {i.kind: i.text for i in inputs}
    assert texts == {'audio': text, 'note': 'say hey sand stop recording'}
    # NOMAD keeps what was heard
    assert fake.archive('a1.archive.json')['data']['text'] == said


@pytest.mark.asyncio
async def test_a_recording_with_its_live_transcript_is_stored_as_transcribed():
    fake = FakeNomad()
    live = LiveTranscript(text='spun coat', model='deepgram/nova-3', by=USER_ID)

    async with open_client(fake) as client:
        service = new_service()
        await service.create_input_collection(client, 'perov_B1_a')
        for upload in (
            AudioUpload(audio=b'AUDIO', filename='live.webm', live=live),
            AudioUpload(audio=b'AUDIO', filename='plain.webm'),
        ):
            await service.add_audio(
                client, UPLOAD_ID, upload, collection_entry_id=SAND_COLLECTION_ID
            )

    stored = {
        name.split('_')[-1].split('.')[0]: name.removesuffix('.archive.json')
        for name in fake.raw_files
        if name.endswith('.webm.archive.json')
    }
    assert _versions(fake, stored['live']) == [
        ('deepgram/nova-3', USER_ID, 'spun coat')
    ]
    data = fake.archive(stored['live'] + '.archive.json')['data']
    assert data['transcription_status'] == 'COMPLETED'
    # without one NOMAD transcribes the recording
    plain = fake.archive(stored['plain'] + '.archive.json')['data']
    assert not {'text', 'text_versions', 'transcription_status'} & set(plain)


@pytest.mark.asyncio
async def test_every_revision_is_kept_as_a_version():
    note = {'text': 'anneal', 'source': 'user', 'by': USER_ID}
    fake = _fake_with_inputs(
        audio={'text': 'spun coat', 'text_versions': [HEARD]},
        note={'text': 'anneal', 'text_versions': [note]},
    )

    async with open_client(fake) as client:
        service = new_service()
        for entry_id, text in (
            ('a1', 'spin coated'),
            ('a1', 'spin coated twice'),
            ('n1', 'anneal 10 min'),
        ):
            await service.revise_input(
                client,
                UPLOAD_ID,
                entry_id,
                text,
                collection_entry_id=SAND_COLLECTION_ID,
                by='user-2',
            )

    assert _versions(fake, 'a1') == [
        ('whisper-large-v3', USER_ID, 'spun coat'),
        ('user', 'user-2', 'spin coated'),
        ('user', 'user-2', 'spin coated twice'),
    ]
    assert _versions(fake, 'n1') == [
        ('user', USER_ID, 'anneal'),
        ('user', 'user-2', 'anneal 10 min'),
    ]


@pytest.mark.asyncio
async def test_a_text_without_its_version_is_kept_when_it_is_revised():
    # saved in NOMAD and not processed yet: voice-eln has not added its version
    fake = _fake_with_inputs(
        audio={'text': 'spin coated', 'text_versions': [HEARD]}, note={'text': 'n'}
    )

    async with open_client(fake) as client:
        await new_service().revise_input(
            client,
            UPLOAD_ID,
            'a1',
            'spin coated twice',
            collection_entry_id=SAND_COLLECTION_ID,
            by=USER_ID,
        )

    assert _versions(fake, 'a1') == [
        ('whisper-large-v3', USER_ID, 'spun coat'),
        ('user', None, 'spin coated'),
        ('user', USER_ID, 'spin coated twice'),
    ]


@pytest.mark.asyncio
async def test_revise_rejects_an_entry_outside_the_collection():
    fake = _fake_with_inputs(audio={}, note={'text': 'n'})
    puts_before = fake.put_attempts

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await new_service().revise_input(
                client,
                UPLOAD_ID,
                'x1',
                'hijack',
                collection_entry_id=SAND_COLLECTION_ID,
                by=USER_ID,
            )

    assert excinfo.value.status_code == HTTPStatus.NOT_FOUND
    assert fake.put_attempts == puts_before


@pytest.mark.asyncio
async def test_revise_label_sets_and_clears_on_both_input_kinds():
    fake = _fake_with_inputs(audio={'text': 'machine'}, note={'text': 'n'})

    async with open_client(fake) as client:
        service = new_service()
        for entry_id, kind in (('a1', 'audio'), ('n1', 'note')):
            assert (
                await service.revise_input_label(
                    client,
                    UPLOAD_ID,
                    entry_id,
                    '  spin coating ',
                    collection_entry_id=SAND_COLLECTION_ID,
                )
                == kind
            )
            data = fake.archive(f'{entry_id}.archive.json')['data']
            assert data['label'] == 'spin coating'

            await service.revise_input_label(
                client, UPLOAD_ID, entry_id, '', collection_entry_id=SAND_COLLECTION_ID
            )
            assert 'label' not in fake.archive(f'{entry_id}.archive.json')['data']

    # the label edit leaves the input's content alone
    assert fake.archive('a1.archive.json')['data']['text'] == 'machine'
    assert fake.archive('n1.archive.json')['data']['text'] == 'n'


@pytest.mark.asyncio
async def test_revise_label_rejects_an_entry_outside_the_collection():
    fake = _fake_with_inputs(audio={}, note={'text': 'n'})
    puts_before = fake.put_attempts

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await new_service().revise_input_label(
                client,
                UPLOAD_ID,
                'x1',
                'hijack',
                collection_entry_id=SAND_COLLECTION_ID,
            )

    assert excinfo.value.status_code == HTTPStatus.NOT_FOUND
    assert fake.put_attempts == puts_before


@pytest.mark.asyncio
async def test_concurrent_revisions_of_one_input_keep_both_changes():
    fake = _fake_with_inputs(audio={'text': 'machine'}, note={'text': 'n'})

    async def interleaving(request: httpx.Request) -> httpx.Response:
        # yield on every request so the two revisions actually overlap
        await asyncio.sleep(0)
        return fake(request)

    async with open_client(interleaving) as client:
        service = new_service()
        await asyncio.gather(
            service.revise_input(
                client,
                UPLOAD_ID,
                'a1',
                'fixed',
                collection_entry_id=SAND_COLLECTION_ID,
                by=USER_ID,
            ),
            service.revise_input_label(
                client,
                UPLOAD_ID,
                'a1',
                'anneal',
                collection_entry_id=SAND_COLLECTION_ID,
            ),
        )

    audio = fake.archive('a1.archive.json')['data']
    assert audio['text'] == 'fixed'
    assert audio['label'] == 'anneal'


@pytest.mark.asyncio
async def test_delete_note_removes_its_archive_and_reference():
    fake = _fake_with_inputs(audio={}, note={'text': 'n'})

    async with open_client(fake) as client:
        await new_service().delete_input(
            client, UPLOAD_ID, 'n1', collection_entry_id=SAND_COLLECTION_ID
        )

    assert 'n1.archive.json' not in fake.raw_files
    collection = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert collection['notes'] == []
    assert collection['audios'] == [entry_ref(UPLOAD_ID, 'a1')]


@pytest.mark.asyncio
async def test_delete_recording_removes_archive_audio_and_reference():
    fake = _fake_with_inputs(audio={'raw_audio': 'rec.webm'}, note={'text': 'n'})
    fake.raw_files['rec.webm'] = b'AUDIO'

    async with open_client(fake) as client:
        await new_service().delete_input(
            client, UPLOAD_ID, 'a1', collection_entry_id=SAND_COLLECTION_ID
        )

    assert 'a1.archive.json' not in fake.raw_files
    assert 'rec.webm' not in fake.raw_files
    collection = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert collection['audios'] == []
    assert collection['notes'] == [entry_ref(UPLOAD_ID, 'n1')]


@pytest.mark.asyncio
async def test_delete_rejects_an_entry_outside_the_collection():
    fake = _fake_with_inputs(audio={}, note={'text': 'n'})
    files_before = dict(fake.raw_files)

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await new_service().delete_input(
                client, UPLOAD_ID, 'x1', collection_entry_id=SAND_COLLECTION_ID
            )

    assert excinfo.value.status_code == HTTPStatus.NOT_FOUND
    assert fake.raw_files == files_before


@pytest.mark.asyncio
async def test_delete_drops_the_reference_before_a_failing_file_delete():
    fake = _fake_with_inputs(audio={}, note={'text': 'n'})

    def failing_deletes(request: httpx.Request) -> httpx.Response:
        if request.method == 'DELETE':
            return httpx.Response(500, json={'detail': 'boom'})
        return fake(request)

    async with open_client(failing_deletes) as client:
        with pytest.raises(NomadAPIError):
            await new_service().delete_input(
                client, UPLOAD_ID, 'n1', collection_entry_id=SAND_COLLECTION_ID
            )

    # an unreferenced file is left, not a reference to a missing entry
    assert 'n1.archive.json' in fake.raw_files
    assert fake.archive(EXPERIMENT_MAINFILE)['data']['notes'] == []


@pytest.mark.asyncio
async def test_concurrent_deletes_of_two_inputs_drop_both_references():
    fake = _fake_with_inputs(audio={}, note={'text': 'n'})

    async def interleaving(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        return fake(request)

    async with open_client(interleaving) as client:
        service = new_service()
        await asyncio.gather(
            service.delete_input(
                client, UPLOAD_ID, 'a1', collection_entry_id=SAND_COLLECTION_ID
            ),
            service.delete_input(
                client, UPLOAD_ID, 'n1', collection_entry_id=SAND_COLLECTION_ID
            ),
        )

    collection = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert (collection['audios'], collection['notes']) == ([], [])


@pytest.mark.asyncio
async def test_concurrent_adds_keep_both_references(monkeypatch):
    fake = FakeNomad()

    # both notes made in one microsecond
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 16, 10, 0, tzinfo=tz)

    monkeypatch.setattr(voice_eln, 'datetime', Frozen)

    async def interleaving(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        return fake(request)

    async with open_client(interleaving) as client:
        service = new_service()
        await service.create_input_collection(client, 'perov_B1_a')
        first, second = await asyncio.gather(
            *(
                service.add_written_note(
                    client,
                    UPLOAD_ID,
                    'a step',
                    by=USER_ID,
                    collection_entry_id=SAND_COLLECTION_ID,
                )
                for _ in range(2)
            )
        )

    assert first.entry_id != second.entry_id
    notes = fake.archive(EXPERIMENT_MAINFILE)['data']['notes']
    assert sorted(notes) == sorted(
        entry_ref(UPLOAD_ID, handle.entry_id) for handle in (first, second)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [HTTPStatus.OK, HTTPStatus.NOT_FOUND])
async def test_delete_input_collection_deletes_the_upload(status):
    requests = []

    def handler(request):
        requests.append((request.method, request.url.path))
        return httpx.Response(status)

    async with open_client(handler) as client:
        await new_service().delete_input_collection(client, 'up1')

    assert requests == [('DELETE', '/nomad-oasis/api/v1/uploads/up1')]


@pytest.mark.asyncio
async def test_delete_input_collection_reports_a_refusal():
    def handler(request):
        return httpx.Response(HTTPStatus.BAD_REQUEST, json={'detail': 'processing'})

    async with open_client(handler) as client:
        with pytest.raises(NomadAPIError) as info:
            await new_service().delete_input_collection(client, 'up1')

    assert info.value.step == 'delete_upload'


@pytest.mark.asyncio
async def test_rename_writes_the_entry_and_the_upload_name():
    fake = fake_with_collection('batch 7')

    async with open_client(fake) as client:
        renamed = await new_service().rename_input_collection(
            client, UPLOAD_ID, SAND_COLLECTION_ID, '  batch   8 '
        )

    assert (renamed.upload_id, renamed.entry_id, renamed.name) == (
        UPLOAD_ID,
        SAND_COLLECTION_ID,
        'batch 8',
    )
    assert fake.upload_name == 'batch 8'
    data = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert data['name'] == 'batch 8'
    # the rest of the collection is left as it was
    assert data['description'] == 'batch.xlsx'
    assert data['notes'] == []


@pytest.mark.asyncio
async def test_rename_waits_out_processing_and_a_blocked_edit():
    fake = fake_with_collection('batch 7')
    fake.processing_polls = 2  # a job is writing when the rename comes
    fake.blocked_edits = 1  # and another write slips in before the edit

    async with open_client(fake) as client:
        renamed = await new_service().rename_input_collection(
            client, UPLOAD_ID, SAND_COLLECTION_ID, 'batch 8'
        )

    assert renamed.name == 'batch 8'
    assert fake.upload_name == 'batch 8'
    assert fake.put_attempts == 1
    assert fake.archive(EXPERIMENT_MAINFILE)['data']['name'] == 'batch 8'


@pytest.mark.asyncio
async def test_rename_leaves_the_entry_when_the_upload_refuses():
    fake = fake_with_collection('batch 7')
    fake.edit_refused = True

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await new_service().rename_input_collection(
                client, UPLOAD_ID, SAND_COLLECTION_ID, 'batch 8'
            )

    # refused at once: no processing to wait out, no retry till the timeout
    assert excinfo.value.status_code == HTTPStatus.BAD_REQUEST
    assert fake.put_attempts == 0
    assert fake.archive(EXPERIMENT_MAINFILE)['data']['name'] == 'batch 7'


@pytest.mark.asyncio
async def test_rename_refuses_a_blank_name_without_asking_nomad():
    fake = fake_with_collection('batch 7')

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await new_service().rename_input_collection(
                client, UPLOAD_ID, SAND_COLLECTION_ID, '  \n '
            )

    assert excinfo.value.status_code == HTTPStatus.BAD_REQUEST
    assert fake.upload_name is None
    assert fake.put_attempts == 0


def test_the_upload_of_a_reference():
    assert upload_id_from_ref(entry_ref('up-1', 'e-1')) == 'up-1'
    with pytest.raises(NomadAPIError):
        upload_id_from_ref('e-1')
