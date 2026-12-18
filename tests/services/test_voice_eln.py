import asyncio
import json
from datetime import datetime
from email import message_from_bytes
from http import HTTPStatus

import httpx
import pytest
from nomad.utils import generate_entry_id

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
    SENDING_FILE,
    WRITTEN_NOTE_M_DEF,
    AudioUpload,
    EntryHandle,
    LiveTranscript,
    VoiceElnService,
    normalize_audio_filename,
)

BASE_URL = 'http://localhost:8000/nomad-oasis/api/v1'
UPLOAD_ID = 'up-123'
USER_ID = 'user-1'
SAND_COLLECTION_ID = generate_entry_id(UPLOAD_ID, EXPERIMENT_MAINFILE)


def _service() -> VoiceElnService:
    # retry_interval_s=0: no sleeps in tests
    return VoiceElnService(BASE_URL, retry_interval_s=0, write_timeout_s=5)


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url=BASE_URL)


class _FakeNomad:
    """Programmable NOMAD API: upload status, raw files, and entry queries.

    `entries` maps entry ids to mainfiles: an entry-id query finds its
    mainfile and the entry's archive is that raw file, as if processed.

    `processing_polls` makes that many status GETs report process_running
    before the upload goes idle. `blocked_writes` rejects that many PUTs
    with NOMAD's processing-lock error (the check-then-PUT race).
    """

    def __init__(
        self,
        query_results=None,
        processing_polls=0,
        blocked_writes=0,
        published=False,
        upload_exists=True,
    ):
        self.raw_files: dict[str, bytes] = {}
        self.edit_refused = False  # every upload edit answers 400, for good
        self.blocked_edits = 0  # edits refused by processing, like blocked_writes
        self.upload_name: str | None = None
        self.entries: dict[str, str] = {}
        self.query_results = query_results or []
        self.processing_polls = processing_polls
        self.blocked_writes = blocked_writes
        self.published = published
        self.upload_exists = upload_exists
        self.put_attempts = 0

    def _status(self) -> httpx.Response:
        if not self.upload_exists:
            return httpx.Response(404, json={'detail': 'upload not found'})
        running = self.processing_polls > 0
        if running:
            self.processing_polls -= 1
        return httpx.Response(
            200,
            json={'data': {'process_running': running, 'published': self.published}},
        )

    def _put_raw(self, request: httpx.Request) -> httpx.Response:
        self.put_attempts += 1
        if self.blocked_writes > 0:
            self.blocked_writes -= 1
            # after a blocked PUT the service re-checks the status; report
            # processing once so it retries instead of failing
            self.processing_polls = max(self.processing_polls, 1)
            return httpx.Response(
                400,
                json={'detail': 'The upload is currently blocked by another process.'},
            )
        if 'file_name' not in request.url.params:  # several files at once
            kind = request.headers['content-type'].encode()
            message = message_from_bytes(
                b'Content-Type: ' + kind + b'\r\n\r\n' + request.content
            )
            for part in message.get_payload():
                self.raw_files[part.get_filename()] = part.get_payload(decode=True)
            return httpx.Response(200, json={})
        name = request.url.params['file_name']
        if '/' in name:
            return httpx.Response(400, json={'detail': 'Bad file name provided.'})
        directory = request.url.path.split('/raw/', 1)[1].strip('/')
        full_name = f'{directory}/{name}' if directory else name
        self.raw_files[full_name] = request.content
        return httpx.Response(200, json={})

    def _raw(self, request: httpx.Request) -> httpx.Response:
        if request.method == 'PUT':
            return self._put_raw(request)
        name = request.url.path.split('/raw/', 1)[1]
        if name not in self.raw_files:
            return httpx.Response(404, json={'detail': 'not found'})
        if request.method == 'DELETE':
            del self.raw_files[name]
            return httpx.Response(200, json={})
        return httpx.Response(200, content=self.raw_files[name])

    def _entries(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == 'POST' and path.endswith('/entries/query'):
            entry_id = json.loads(request.content)['query'].get('entry_id')
            if not (self.entries and entry_id):
                return httpx.Response(200, json={'data': self.query_results})
            found = self.entries.get(entry_id)
            data = [{'mainfile': found}] if found else []
            return httpx.Response(200, json={'data': data})
        mainfile = self.entries.get(path.split('/entries/')[1].split('/')[0])
        if request.method != 'GET' or mainfile not in self.raw_files:
            return httpx.Response(404, json={'detail': f'unexpected {path}'})
        archive = json.loads(self.raw_files[mainfile])
        return httpx.Response(200, json={'data': {'archive': archive}})

    def _upload_post(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith('/uploads'):
            return httpx.Response(200, json={'upload_id': UPLOAD_ID})
        if path.endswith(f'/uploads/{UPLOAD_ID}/edit'):
            if self.edit_refused:  # for good: nothing is processing
                return httpx.Response(400, json={'detail': 'The upload is published'})
            if self.blocked_edits > 0:
                self.blocked_edits -= 1
                self.processing_polls = max(self.processing_polls, 1)
                return httpx.Response(400, json={'detail': 'The upload is processing'})
            self.upload_name = json.loads(request.content)['metadata']['upload_name']
            # the edit is itself a NOMAD process: the next write waits for it
            self.processing_polls = max(self.processing_polls, 1)
            return httpx.Response(200, json={})
        return httpx.Response(404, json={'detail': f'unexpected {path}'})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == 'POST' and '/uploads' in path and '/raw/' not in path:
            return self._upload_post(request)
        if f'/uploads/{UPLOAD_ID}/raw/' in path:
            return self._raw(request)
        if request.method == 'GET' and '/uploads/' in path:
            if path.endswith('/uploads/' + UPLOAD_ID):
                return self._status()
            return httpx.Response(404, json={'detail': 'upload not found'})
        if '/entries/' in path:
            return self._entries(request)
        return httpx.Response(404, json={'detail': f'unexpected {path}'})

    def archive(self, mainfile: str) -> dict:
        return json.loads(self.raw_files[mainfile])


@pytest.mark.asyncio
async def test_create_writes_only_the_collection():
    fake = _FakeNomad()

    async with _client(fake) as client:
        await _service().create_input_collection(client, 'scratch')

    collection = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert 'notes' not in collection
    assert list(fake.raw_files) == [EXPERIMENT_MAINFILE]


@pytest.mark.asyncio
async def test_add_audio_without_collection_stores_no_file():
    # fail before storing the audio: an orphaned file could never be
    # referenced, and retries would deposit more copies
    fake = _FakeNomad()

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await _service().add_audio(
                client,
                UPLOAD_ID,
                AudioUpload(audio=b'AUDIO', filename='rec.m4a'),
                collection_entry_id=SAND_COLLECTION_ID,
            )

    assert excinfo.value.status_code == HTTPStatus.NOT_FOUND
    assert fake.raw_files == {}


@pytest.mark.asyncio
async def test_add_note_writes_labeled_note_and_references_it():
    fake = _FakeNomad()

    async with _client(fake) as client:
        service = _service()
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
    fake = _FakeNomad(query_results=[{'mainfile': 'exp/my_collection.archive.json'}])
    fake.raw_files['exp/my_collection.archive.json'] = json.dumps(
        {'data': {'m_def': 'x', 'name': 'manual'}}
    ).encode()

    async with _client(fake) as client:
        result = await _service().add_written_note(
            client, UPLOAD_ID, 'a step', by=USER_ID, collection_entry_id='e-nested'
        )

    collection = fake.archive('exp/my_collection.archive.json')['data']
    assert collection['notes'] == [entry_ref(UPLOAD_ID, result.entry_id)]


@pytest.mark.asyncio
async def test_append_handles_null_refs_field():
    # NOMAD deserializes explicit nulls (its "unset" value); appending to
    # a collection with '"notes": null' must not crash with a TypeError
    fake = _FakeNomad()
    fake.raw_files[EXPERIMENT_MAINFILE] = json.dumps(
        {'data': {'m_def': 'x', 'name': 'n', 'notes': None}}
    ).encode()

    async with _client(fake) as client:
        result = await _service().add_written_note(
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
    fake = _FakeNomad()
    fake.raw_files[EXPERIMENT_MAINFILE] = json.dumps({'data': [1, 2]}).encode()

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError, match='no data section'):
            await _service().add_written_note(
                client,
                UPLOAD_ID,
                'a step',
                by=USER_ID,
                collection_entry_id=SAND_COLLECTION_ID,
            )


@pytest.mark.asyncio
async def test_list_input_collections_returns_summaries():
    fake = _FakeNomad(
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

    async with _client(fake) as client:
        experiments = await _service().list_input_collections(client)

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
    fake = _FakeNomad(processing_polls=2)

    async with _client(fake) as client:
        service = _service()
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
    fake = _FakeNomad(processing_polls=polls_left)
    fake.raw_files['sheet_edit/uploaded.xlsx.origin'] = b'xlsx'
    fake.raw_files[EXPERIMENT_MAINFILE] = json.dumps(
        {'data': {'name': 'batch 7', 'description': 'batch 7.xlsx'}}
    ).encode()

    async with _client(fake) as client:
        service = _service()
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
    fake = _FakeNomad(blocked_writes=1)

    async with _client(fake) as client:
        await _service().create_input_collection(client, 'x')

    assert EXPERIMENT_MAINFILE in fake.raw_files


@pytest.mark.asyncio
async def test_write_to_unknown_upload_raises_not_found():
    fake = _FakeNomad(upload_exists=False)

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await _service().add_written_note(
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
    fake = _FakeNomad()

    async with _client(fake) as client:
        service = _service()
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
    fake = _FakeNomad(query_results=[{'mainfile': 'second.archive.json'}])
    fake.raw_files['second.archive.json'] = json.dumps(
        {'data': {'m_def': 'x', 'name': 'second'}}
    ).encode()

    async with _client(fake) as client:
        result = await _service().add_written_note(
            client, UPLOAD_ID, 'a step', by=USER_ID, collection_entry_id='e-second'
        )

    collection = fake.archive('second.archive.json')['data']
    assert collection['notes'] == [entry_ref(UPLOAD_ID, result.entry_id)]


@pytest.mark.asyncio
async def test_unknown_collection_entry_id_raises_not_found():
    fake = _FakeNomad(query_results=[])

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await _service().add_audio(
                client,
                UPLOAD_ID,
                AudioUpload(audio=b'AUDIO', filename='rec.m4a'),
                collection_entry_id='e-gone',
            )

    assert excinfo.value.status_code == HTTPStatus.NOT_FOUND
    assert fake.raw_files == {}


@pytest.mark.asyncio
async def test_write_to_published_upload_is_rejected():
    fake = _FakeNomad(published=True)

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError, match='published'):
            await _service().add_written_note(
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

    async with _client(handler) as client:
        with pytest.raises(NomadAuthError):
            await _service().create_input_collection(client, 'x')


def test_build_client_sends_bearer_token():
    client = _service().build_client('tok-1')
    assert client.headers['Authorization'] == 'Bearer tok-1'


def test_normalize_audio_filename():
    # Safari's MediaRecorder output is MPEG-4 audio: store it as .m4a so
    # the voice-eln parser matches it
    assert normalize_audio_filename('recording.mp4') == 'recording.m4a'
    assert normalize_audio_filename('REC.M4A') == 'REC.m4a'
    assert normalize_audio_filename('a.webm') == 'a.webm'
    assert normalize_audio_filename('notes.txt') is None
    assert normalize_audio_filename('no_extension') is None


def _fake_with_inputs(audio: dict, note: dict) -> _FakeNomad:
    """An experiment whose collection references one audio and one note;
    entry 'x1' exists in the upload but is not an input of it."""
    fake = _FakeNomad()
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


def _versions(fake: _FakeNomad, entry_id: str) -> list[tuple]:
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

    async with _client(fake) as client:
        inputs = await _service().collect_inputs(client, UPLOAD_ID, SAND_COLLECTION_ID)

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

    async with _client(fake) as client:
        inputs = await _service().collect_inputs(client, UPLOAD_ID, SAND_COLLECTION_ID)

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

    async with _client(fake) as client:
        inputs = await _service().collect_inputs(client, UPLOAD_ID, SAND_COLLECTION_ID)

    texts = {i.kind: i.text for i in inputs}
    assert texts == {'audio': text, 'note': 'say hey sand stop recording'}
    # NOMAD keeps what was heard
    assert fake.archive('a1.archive.json')['data']['text'] == said


@pytest.mark.asyncio
async def test_a_recording_with_its_live_transcript_is_stored_as_transcribed():
    fake = _FakeNomad()
    live = LiveTranscript(text='spun coat', model='deepgram/nova-3', by=USER_ID)

    async with _client(fake) as client:
        service = _service()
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

    async with _client(fake) as client:
        service = _service()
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

    async with _client(fake) as client:
        await _service().revise_input(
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

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await _service().revise_input(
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

    async with _client(fake) as client:
        service = _service()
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

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await _service().revise_input_label(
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

    async with _client(interleaving) as client:
        service = _service()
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

    async with _client(fake) as client:
        await _service().delete_input(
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

    async with _client(fake) as client:
        await _service().delete_input(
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

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await _service().delete_input(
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

    async with _client(failing_deletes) as client:
        with pytest.raises(NomadAPIError):
            await _service().delete_input(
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

    async with _client(interleaving) as client:
        service = _service()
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
    fake = _FakeNomad()

    # both notes made in one microsecond
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 16, 10, 0, tzinfo=tz)

    monkeypatch.setattr(voice_eln, 'datetime', Frozen)

    async def interleaving(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        return fake(request)

    async with _client(interleaving) as client:
        service = _service()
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

    async with _client(handler) as client:
        await _service().delete_input_collection(client, 'up1')

    assert requests == [('DELETE', '/nomad-oasis/api/v1/uploads/up1')]


@pytest.mark.asyncio
async def test_delete_input_collection_reports_a_refusal():
    def handler(request):
        return httpx.Response(HTTPStatus.BAD_REQUEST, json={'detail': 'processing'})

    async with _client(handler) as client:
        with pytest.raises(NomadAPIError) as info:
            await _service().delete_input_collection(client, 'up1')

    assert info.value.step == 'delete_upload'


def _fake_with_collection(name: str) -> _FakeNomad:
    fake = _FakeNomad()
    fake.raw_files[EXPERIMENT_MAINFILE] = json.dumps(
        {'data': {'name': name, 'description': 'batch.xlsx', 'notes': []}}
    ).encode()
    return fake


@pytest.mark.asyncio
async def test_rename_writes_the_entry_and_the_upload_name():
    fake = _fake_with_collection('batch 7')

    async with _client(fake) as client:
        renamed = await _service().rename_input_collection(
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
    fake = _fake_with_collection('batch 7')
    fake.processing_polls = 2  # a job is writing when the rename comes
    fake.blocked_edits = 1  # and another write slips in before the edit

    async with _client(fake) as client:
        renamed = await _service().rename_input_collection(
            client, UPLOAD_ID, SAND_COLLECTION_ID, 'batch 8'
        )

    assert renamed.name == 'batch 8'
    assert fake.upload_name == 'batch 8'
    assert fake.put_attempts == 1
    assert fake.archive(EXPERIMENT_MAINFILE)['data']['name'] == 'batch 8'


@pytest.mark.asyncio
async def test_rename_leaves_the_entry_when_the_upload_refuses():
    fake = _fake_with_collection('batch 7')
    fake.edit_refused = True

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await _service().rename_input_collection(
                client, UPLOAD_ID, SAND_COLLECTION_ID, 'batch 8'
            )

    # refused at once: no processing to wait out, no retry till the timeout
    assert excinfo.value.status_code == HTTPStatus.BAD_REQUEST
    assert fake.put_attempts == 0
    assert fake.archive(EXPERIMENT_MAINFILE)['data']['name'] == 'batch 7'


@pytest.mark.asyncio
async def test_rename_refuses_a_blank_name_without_asking_nomad():
    fake = _fake_with_collection('batch 7')

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await _service().rename_input_collection(
                client, UPLOAD_ID, SAND_COLLECTION_ID, '  \n '
            )

    assert excinfo.value.status_code == HTTPStatus.BAD_REQUEST
    assert fake.upload_name is None
    assert fake.put_attempts == 0


# --- sending the sheet to an upload of its own ------------------------------

DATA_UPLOAD_ID = 'up-data'
LEFT_UPLOAD_ID = 'up-left'  # of an earlier send that did not finish
SHEET_NAME = 'KIT_Synth_20250101_B1_0.xlsx'


class _FakeNomadWithData:
    """`_FakeNomad` for the sheet's own upload, plus the data upload a
    send creates."""

    def __init__(
        self,
        fake: _FakeNomad,
        put_fails: bool | str = False,  # 'no answer': a transport error
        link: str = 'works',
        delete_fails: bool = False,
    ):
        self.fake = fake
        self.put_fails = put_fails
        # 'works'; 'fails': the collection's write is refused; 'lands':
        # written, but NOMAD answers an error all the same; 'unknown':
        # refused, and the collection can't be read after
        self.link = link
        self.link_failed = False
        self.delete_fails = delete_fails
        self.created_name: str | None = None
        self.data_files: dict[str, bytes] = {}
        self.data_params: dict[str, str] = {}
        self.deleted: list[str] = []
        self.gone: set[str] = set()  # data uploads deleted in NOMAD

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == 'POST' and path.endswith('/uploads'):
            self.created_name = request.url.params.get('upload_name')
            return httpx.Response(200, json={'upload_id': DATA_UPLOAD_ID})
        for data_upload_id in (DATA_UPLOAD_ID, LEFT_UPLOAD_ID):
            if f'/uploads/{data_upload_id}' in path:
                return self._data_upload(request, data_upload_id)
        return self._work_upload(request)

    def _work_upload(self, request: httpx.Request) -> httpx.Response:
        if self.link_failed and self.link == 'unknown' and '/raw/' in request.url.path:
            return httpx.Response(502, json={'detail': 'gateway timeout'})
        links = request.url.params.get('file_name') == EXPERIMENT_MAINFILE
        if request.method == 'PUT' and links and self.link != 'works':
            if self.link == 'lands':
                self.fake(request)
            self.link_failed = True
            return httpx.Response(502, json={'detail': 'gateway timeout'})
        return self.fake(request)

    def _data_upload(self, request: httpx.Request, upload_id: str) -> httpx.Response:
        if upload_id in self.gone:
            return httpx.Response(404, json={'detail': 'upload not found'})
        if request.method == 'DELETE':
            if self.delete_fails:
                return httpx.Response(400, json={'detail': 'still processing'})
            self.deleted.append(upload_id)
            return httpx.Response(200, json={})
        if request.method == 'PUT':
            if self.put_fails == 'no answer':
                raise httpx.ReadTimeout('no answer', request=request)
            if self.put_fails:
                return httpx.Response(500, json={'detail': 'disk full'})
            self.data_params = dict(request.url.params)
            self.data_files[request.url.params['file_name']] = request.content
            return httpx.Response(200, json={})
        return httpx.Response(
            200, json={'data': {'process_running': False, 'published': False}}
        )


@pytest.mark.asyncio
async def test_send_puts_the_sheet_into_a_new_upload_and_links_it():
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'))

    async with _client(fake) as client:
        sent = await _service().send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )

    assert fake.created_name == 'KIT_Synth_20250101_B1_0'
    assert fake.data_files == {SHEET_NAME: b'XLSX'}
    # at the upload's top, processed: the parser is to read it
    assert 'trigger_processing' not in fake.data_params
    assert (sent.upload_id, sent.entry_id) == (
        DATA_UPLOAD_ID,
        generate_entry_id(DATA_UPLOAD_ID, SHEET_NAME),
    )
    data = fake.fake.archive(EXPERIMENT_MAINFILE)['data']
    assert data['derived_entries'] == [entry_ref(DATA_UPLOAD_ID, sent.entry_id)]
    assert data['name'] == 'batch 7'  # the rest left as it was


@pytest.mark.asyncio
async def test_a_failed_send_takes_the_new_upload_back():
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'), put_fails=True)

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError):
            await _service().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert fake.deleted == [DATA_UPLOAD_ID]
    assert 'derived_entries' not in fake.fake.archive(EXPERIMENT_MAINFILE)['data']


@pytest.mark.asyncio
async def test_where_a_sheet_was_sent():
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'))

    async with _client(fake) as client:
        service = _service()
        assert await service.sent_sheet(client, UPLOAD_ID, SAND_COLLECTION_ID) is None
        await service.send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )
        sent = await service.sent_sheet(client, UPLOAD_ID, SAND_COLLECTION_ID)

    assert (sent.upload_id, sent.entry_id) == (
        DATA_UPLOAD_ID,
        generate_entry_id(DATA_UPLOAD_ID, SHEET_NAME),
    )


def test_the_upload_of_a_reference():
    assert upload_id_from_ref(entry_ref('up-1', 'e-1')) == 'up-1'
    with pytest.raises(NomadAPIError):
        upload_id_from_ref('e-1')


@pytest.mark.asyncio
async def test_a_failed_link_takes_the_new_upload_back():
    # left there, a second send would put the same samples into NOMAD twice
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'), link='fails')

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as info:
            await _service().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert fake.deleted == [DATA_UPLOAD_ID]
    assert 'nothing was sent' in info.value.detail


@pytest.mark.asyncio
async def test_a_link_that_landed_despite_an_error_is_sent():
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'), link='lands')

    async with _client(fake) as client:
        sent = await _service().send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )

    assert sent.upload_id == DATA_UPLOAD_ID
    assert fake.deleted == []


@pytest.mark.asyncio
async def test_an_upload_that_may_be_linked_stays():
    # deleting it would leave this sheet linking to nothing
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'), link='unknown')

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as info:
            await _service().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert fake.deleted == []
    assert f'in upload {DATA_UPLOAD_ID}, maybe not linked' in info.value.detail


@pytest.mark.asyncio
async def test_an_upload_that_cannot_be_taken_back_is_named():
    fake = _FakeNomadWithData(
        _fake_with_collection('batch 7'), put_fails=True, delete_fails=True
    )

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as info:
            await _service().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert f'upload {DATA_UPLOAD_ID} may hold the sheet' in info.value.detail


@pytest.mark.asyncio
async def test_the_nomad_ids_nomad_has_already():
    queries = []

    def handler(request):
        queries.append(json.loads(request.content))
        # a sample of another upload, and an entry with other lab ids
        lab_ids = ['KIT_S_0_2', 'KIT_']
        return httpx.Response(
            200, json={'data': [{'results': {'eln': {'lab_ids': lab_ids}}}]}
        )

    async with _client(handler) as client:
        used = await _service().lab_ids_in_use(client, ['KIT_S_0_1', 'KIT_S_0_2'])

    assert used == ['KIT_S_0_2']
    # as the parsers look samples up: others' published ones too
    assert queries[0]['owner'] == 'all'
    assert queries[0]['query'] == {
        'results.eln.lab_ids:any': ['KIT_S_0_1', 'KIT_S_0_2']
    }


@pytest.mark.asyncio
async def test_the_nomad_ids_are_looked_up_page_by_page():
    pages = {
        None: (
            {
                'data': [{'results': {'eln': {'lab_ids': ['KIT_S_0_1']}}}],
                'pagination': {'next_page_after_value': 'p2'},
            }
        ),
        'p2': {
            'data': [{'results': {'eln': {'lab_ids': ['KIT_S_0_3']}}}],
            'pagination': {},
        },
    }

    def handler(request):
        after = json.loads(request.content)['pagination'].get('page_after_value')
        return httpx.Response(200, json=pages[after])

    async with _client(handler) as client:
        used = await _service().lab_ids_in_use(
            client, ['KIT_S_0_1', 'KIT_S_0_2', 'KIT_S_0_3']
        )

    assert used == ['KIT_S_0_1', 'KIT_S_0_3']


@pytest.mark.asyncio
async def test_a_sheet_sent_again_replaces_the_one_there():
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'))
    sent = EntryHandle(DATA_UPLOAD_ID, 'sheet-entry')

    async with _client(fake) as client:
        await _service().resend_sheet(client, sent, SHEET_NAME, b'XLSX 2')

    assert fake.data_files == {SHEET_NAME: b'XLSX 2'}
    # processed: the parser reads it again
    assert 'trigger_processing' not in fake.data_params


@pytest.mark.asyncio
async def test_whether_an_upload_is_published():
    def handler(request):
        return httpx.Response(200, json={'data': {'published': True}})

    def gone(request):
        return httpx.Response(404, json={'detail': 'not found'})

    async with _client(handler) as client:
        assert await _service().upload_published(client, DATA_UPLOAD_ID)
    async with _client(gone) as client:
        assert await _service().upload_published(client, DATA_UPLOAD_ID) is None


def _left_by_a_send(fake: _FakeNomadWithData) -> None:
    fake.fake.raw_files[SENDING_FILE] = json.dumps(
        {SAND_COLLECTION_ID: LEFT_UPLOAD_ID}
    ).encode()


@pytest.mark.asyncio
async def test_a_send_records_its_upload_before_the_sheet_goes():
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'), put_fails=True)

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError):
            await _service().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert json.loads(fake.fake.raw_files[SENDING_FILE]) == {
        SAND_COLLECTION_ID: DATA_UPLOAD_ID
    }


@pytest.mark.asyncio
async def test_the_upload_an_earlier_send_left_goes_first():
    # its link and the check of it both failed: the same samples twice else
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'))
    _left_by_a_send(fake)

    async with _client(fake) as client:
        sent = await _service().send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )

    assert fake.deleted == [LEFT_UPLOAD_ID]
    assert sent.upload_id == DATA_UPLOAD_ID
    assert json.loads(fake.fake.raw_files[SENDING_FILE]) == {
        SAND_COLLECTION_ID: DATA_UPLOAD_ID
    }


@pytest.mark.asyncio
async def test_nothing_is_sent_while_an_earlier_upload_stays():
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'), delete_fails=True)
    _left_by_a_send(fake)

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as info:
            await _service().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert info.value.status_code == HTTPStatus.CONFLICT
    assert f'left upload {LEFT_UPLOAD_ID}' in info.value.detail
    assert fake.created_name is None
    assert fake.data_files == {}


@pytest.mark.asyncio
async def test_an_earlier_upload_deleted_in_nomad_is_no_obstacle():
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'))
    _left_by_a_send(fake)
    fake.gone.add(LEFT_UPLOAD_ID)

    async with _client(fake) as client:
        sent = await _service().send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )

    assert sent.upload_id == DATA_UPLOAD_ID
    assert fake.deleted == []


@pytest.mark.asyncio
async def test_a_send_without_an_answer_is_a_nomad_error():
    # not an httpx error: the endpoint answers 502, not 500
    fake = _FakeNomadWithData(_fake_with_collection('batch 7'), put_fails='no answer')

    async with _client(fake) as client:
        with pytest.raises(NomadAPIError) as info:
            await _service().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert fake.deleted == [DATA_UPLOAD_ID]
    assert 'nothing was sent' in info.value.detail


def _batches_nomad(pages: list[list[dict]], counts: dict[str, int], queries: list):
    """NOMAD with the batch sheets in pages, and samples per upload."""

    def handler(request):
        query = json.loads(request.content)
        queries.append(query)
        if 'aggregations' in query:
            buckets = [{'value': u, 'count': n} for u, n in counts.items()]
            return httpx.Response(
                200, json={'aggregations': {'per_upload': {'terms': {'data': buckets}}}}
            )
        at = int(query['pagination'].get('page_after_value') or 0)
        more = {'next_page_after_value': str(at + 1)} if at + 1 < len(pages) else {}
        return httpx.Response(200, json={'data': pages[at], 'pagination': more})

    return handler


def _sheet(entry_id, upload_id, mainfile, status='SUCCESS', **more):
    return {
        'entry_id': entry_id,
        'upload_id': upload_id,
        'mainfile': mainfile,
        'process_status': status,
        **more,
    }


@pytest.mark.asyncio
async def test_the_batches_are_the_sheets_the_lab_parser_read():
    queries = []
    pages = [
        [
            _sheet(
                'e-a',
                'up-a',
                'KIT_S_20260914_B1_0.xlsx',
                entry_create_time='2026-09-14T10:00:00',
            ),
            _sheet('e-b', 'up-b', 'sheets/B2_0.xlsx', published=True),
        ],
        # on a second page: read when NOMAD could not, and one being read
        [
            _sheet('e-c', 'up-c', 'C.xlsx', status='FAILURE'),
            _sheet('e-d', 'up-d', 'D.xlsx', status='RUNNING'),
        ],
    ]
    handler = _batches_nomad(pages, {'up-a': 43, 'up-b': 40}, queries)

    async with _client(handler) as client:
        batches = await _service().list_batches(client)

    assert [(b.name, b.published, b.samples, b.state) for b in batches] == [
        ('KIT_S_20260914_B1_0', False, 43, 'read'),
        ('B2_0', True, 40, 'read'),
        ('C', False, 0, 'failed'),
        ('D', False, 0, 'reading'),
    ]
    assert batches[0].created == '2026-09-14T10:00:00'
    # the user's own, published ones too
    assert queries[0]['owner'] == 'user'
    assert queries[0]['query'] == {
        'parser_name': 'nomad_perotf.parsers:perotf_experiment_parser'
    }
    assert queries[1]['pagination']['page_after_value'] == '1'
    count = queries[2]
    assert count['query'] == {
        'section_defs.definition_qualified_name': (
            'nomad_perotf.schema_packages.perotf_package.peroTF_Sample'
        ),
        'upload_id:any': ['up-a', 'up-b', 'up-c', 'up-d'],
    }
    assert count['aggregations']['per_upload']['terms'] == {
        'quantity': 'upload_id',
        'size': 4,
    }


@pytest.mark.asyncio
async def test_two_sheets_in_an_upload_have_no_sample_count():
    # whose the upload's samples are is not known
    pages = [[_sheet('e-1', 'up', 'A.xlsx'), _sheet('e-2', 'up', 'B.xlsx')]]

    async with _client(_batches_nomad(pages, {'up': 43}, [])) as client:
        batches = await _service().list_batches(client)

    assert [b.samples for b in batches] == [None, None]


@pytest.mark.asyncio
async def test_no_batches_asks_nothing_more():
    queries = []

    def handler(request):
        queries.append(request)
        return httpx.Response(200, json={'data': [], 'pagination': {}})

    async with _client(handler) as client:
        assert await _service().list_batches(client) == []

    assert len(queries) == 1
