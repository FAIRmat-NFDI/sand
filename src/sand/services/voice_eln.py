import asyncio
import json
import posixpath
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus

import httpx
from nomad.utils import generate_entry_id

from sand.services.nomad_api import (
    UNPROCESSED_DIR,
    XLSX_CONTENT_TYPE,
    NomadAPIError,
    RawFileWriter,
    build_client,
    check_response,
    create_upload,
    delete_upload,
    entry_id_from_ref,
    entry_mainfile,
    entry_ref,
    gui_entry_url,
    gui_upload_url,
    upload_id_from_ref,
)
from sand.services.stop_command import without_stop

INPUT_COLLECTION_M_DEF = (
    'nomad_voice_eln.schema_packages.schema_package.InputCollection'
)
WRITTEN_NOTE_M_DEF = 'nomad_voice_eln.schema_packages.schema_package.WrittenNote'
AUDIO_INPUT_M_DEF = 'nomad_voice_eln.schema_packages.schema_package.AudioInput'
# voice-eln's source of a text version a person wrote; else a model's name
USER_SOURCE = 'user'

# The lab's batch sheets in NOMAD: the Excel files its parser reads into a
# batch, its samples and their process steps
BATCH_SHEET_PARSER = 'nomad_perotf.parsers:perotf_experiment_parser'
BATCH_SAMPLE_M_DEF = 'nomad_perotf.schema_packages.perotf_package.peroTF_Sample'

# Mainfile of the InputCollection entry in an experiment upload created by sand.
EXPERIMENT_MAINFILE = 'experiment.archive.json'

# collection entry id -> the data upload its last send made, written before
# the sheet goes there: an upload a failed send left unlinked is found again
SENDING_FILE = f'{UNPROCESSED_DIR}/sending.json'

# Audio types the nomad-voice-eln parser matches (its mainfile_name_re);
# a file with any other extension is stored but never becomes an audio entry.
AUDIO_EXTENSIONS = frozenset({'wav', 'mp3', 'm4a', 'flac', 'ogg', 'webm', 'opus'})

# Equivalent containers stored under an extension the parser matches:
# Safari's MediaRecorder produces audio/mp4, which is m4a (AAC in MPEG-4).
AUDIO_EXTENSION_ALIASES = {'mp4': 'm4a', 'mpeg': 'mp3', 'mpga': 'mp3', 'x-m4a': 'm4a'}


def normalize_audio_filename(filename: str) -> str | None:
    """The name to store an audio file under, or None if the voice-eln
    parser would not turn a file of this type into an AudioInput entry."""
    stem, dot, ext = filename.rpartition('.')
    if not dot:
        return None
    ext = AUDIO_EXTENSION_ALIASES.get(ext.lower(), ext.lower())
    if ext not in AUDIO_EXTENSIONS:
        return None
    return f'{stem}.{ext}'


def _parse_input_datetime(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _last_version(section: dict) -> dict:
    return (section.get('text_versions') or [{}])[-1]


def _set_text(section: dict, text: str, *, source: str, by: str) -> None:
    """Make `text` an input's current text, with its version: voice-eln
    takes a text without one for an edit by the upload's main author."""
    versions = section.get('text_versions') or []
    before = section.get('text')
    if before and before != _last_version(section).get('text'):
        # edited in NOMAD and not processed yet: kept, by whom is not known
        versions.append({'text': before, 'source': USER_SOURCE, 'at': _utc_now_iso()})
    versions.append({'text': text, 'source': source, 'by': by, 'at': _utc_now_iso()})
    section['text'] = text
    section['text_versions'] = versions


@dataclass
class EntryHandle:
    upload_id: str
    entry_id: str


def _batch_state(process_status: str | None) -> str:
    if process_status == 'SUCCESS':
        return 'read'
    if process_status == 'FAILURE':
        return 'failed'
    return 'reading'


def _sent_in(archive: dict) -> EntryHandle | None:
    """The collection's link to its sent sheet (`derived_entries`)."""
    data = archive.get('data')
    refs = data.get('derived_entries') if isinstance(data, dict) else None
    if not refs:
        return None
    return EntryHandle(
        upload_id=upload_id_from_ref(refs[0]), entry_id=entry_id_from_ref(refs[0])
    )


@dataclass(frozen=True)
class LiveTranscript:
    text: str
    model: str
    by: str  # user id


@dataclass(frozen=True)
class AudioUpload:
    audio: bytes
    filename: str
    label: str = ''
    live: LiveTranscript | None = None  # None: NOMAD transcribes it


@dataclass(frozen=True)
class _Note:
    text: str
    label: str
    mainfile: str
    by: str  # user id


@dataclass
class InputCollectionSummary:
    upload_id: str
    entry_id: str
    name: str
    created: str | None = None  # entry_create_time, ISO 8601


@dataclass
class BatchSummary:
    upload_id: str
    entry_id: str
    name: str  # the Excel's file name without '.xlsx'
    created: str | None  # entry_create_time, ISO 8601: sent again, it stays
    published: bool
    # the parser's sample entries in the upload; None with more than one
    # sheet there, whose samples can't be told apart
    samples: int | None
    state: str  # 'read', 'reading', or 'failed': NOMAD's parser could not


@dataclass
class CollectedInput:
    entry_id: str
    kind: str  # 'audio' | 'note'
    text: str | None
    label: str
    datetime: str | None
    # a recording whose current text a person wrote
    corrected: bool = False
    # audio transcription_status (PENDING/COMPLETED/FAILED); None for notes
    status: str | None = None

    @property
    def transcribing(self) -> bool:
        """The machine's text is still to come, and replaces the current one."""
        if self.kind != 'audio' or self.status in ('COMPLETED', 'FAILED'):
            return False
        # no status yet: just uploaded
        return self.text is None or self.status is not None


class VoiceElnService:
    """Manage voice-eln entries for sand experiments.

    One experiment = one NOMAD upload holding an InputCollection entry
    (EXPERIMENT_MAINFILE) plus the WrittenNote entries and audio files.
     Audio files are turned into AudioInput entries by the
    nomad-voice-eln parser and transcribed inside NOMAD.
    """

    def __init__(
        self,
        base_url: str,
        retry_interval_s: float = 1.0,
        write_timeout_s: float = 60.0,
    ) -> None:
        self._base_url = base_url
        self.writer = RawFileWriter(retry_interval_s, write_timeout_s)
        # Revisions read-modify-write the whole input archive; concurrent
        # ones on the same entry (a label edit and a text save) would drop
        # each other's change. Per-process only: enough for one app worker.
        self._input_locks: dict[str, asyncio.Lock] = {}
        # Same for the collection archive: adding and deleting rewrite it
        # whole.
        self._collection_locks: dict[tuple[str, str], asyncio.Lock] = {}

    def build_client(self, token: str) -> httpx.AsyncClient:
        return build_client(self._base_url, token)

    def entry_url(self, upload_id: str, entry_id: str) -> str:
        return gui_entry_url(self._base_url, upload_id, entry_id)

    def upload_url(self, upload_id: str) -> str:
        return gui_upload_url(self._base_url, upload_id)

    async def list_input_collections(
        self, client: httpx.AsyncClient
    ) -> list[InputCollectionSummary]:
        """The user's unpublished InputCollection entries (published ones
        are read-only)."""
        entries: list[dict] = []
        page_after_value = None
        while True:
            pagination = {
                'page_size': 100,
                'order_by': 'entry_create_time',
                'order': 'desc',
            }
            if page_after_value:
                pagination['page_after_value'] = page_after_value
            response = await client.post(
                '/entries/query',
                json={
                    'owner': 'user',
                    'query': {
                        'section_defs.definition_qualified_name': (
                            INPUT_COLLECTION_M_DEF
                        ),
                        'published': False,
                    },
                    'required': {
                        'include': [
                            'entry_id',
                            'upload_id',
                            'entry_name',
                            'entry_create_time',
                        ]
                    },
                    'pagination': pagination,
                },
            )
            check_response(response, step='list_input_collections')
            body = response.json()
            page = body.get('data', [])
            entries.extend(page)
            page_after_value = body.get('pagination', {}).get('next_page_after_value')
            if not page_after_value or not page:
                break
        return [
            InputCollectionSummary(
                upload_id=entry['upload_id'],
                entry_id=entry['entry_id'],
                name=entry.get('entry_name') or '',
                created=entry.get('entry_create_time'),
            )
            for entry in entries
        ]

    async def list_batches(self, client: httpx.AsyncClient) -> list[BatchSummary]:
        """The user's batch sheets in NOMAD, newest first, published ones
        too: a new batch can start from one."""
        entries: list[dict] = []
        page_after_value = None
        while True:
            pagination = {
                'page_size': 100,
                'order_by': 'entry_create_time',
                'order': 'desc',
            }
            if page_after_value:
                pagination['page_after_value'] = page_after_value
            response = await client.post(
                '/entries/query',
                json={
                    'owner': 'user',
                    'query': {'parser_name': BATCH_SHEET_PARSER},
                    'required': {
                        'include': [
                            'entry_id',
                            'upload_id',
                            'mainfile',
                            'entry_create_time',
                            'published',
                            'process_status',
                        ]
                    },
                    'pagination': pagination,
                },
            )
            check_response(response, step='list_batches')
            body = response.json()
            page = body.get('data', [])
            entries.extend(page)
            page_after_value = body.get('pagination', {}).get('next_page_after_value')
            if not page_after_value or not page:
                break
        samples = await self._samples_per_upload(
            client, sorted({e['upload_id'] for e in entries})
        )
        sheets = Counter(e['upload_id'] for e in entries)
        return [
            BatchSummary(
                upload_id=e['upload_id'],
                entry_id=e['entry_id'],
                name=posixpath.splitext(posixpath.basename(e.get('mainfile', '')))[0],
                created=e.get('entry_create_time'),
                published=bool(e.get('published')),
                samples=(
                    samples.get(e['upload_id'], 0)
                    if sheets[e['upload_id']] == 1
                    else None
                ),
                state=_batch_state(e.get('process_status')),
            )
            for e in entries
        ]

    async def _samples_per_upload(
        self, client: httpx.AsyncClient, upload_ids: list[str]
    ) -> dict[str, int]:
        if not upload_ids:
            return {}
        response = await client.post(
            '/entries/query',
            json={
                'owner': 'user',
                'query': {
                    'section_defs.definition_qualified_name': BATCH_SAMPLE_M_DEF,
                    'upload_id:any': upload_ids,
                },
                'pagination': {'page_size': 0},
                'aggregations': {
                    'per_upload': {
                        'terms': {'quantity': 'upload_id', 'size': len(upload_ids)}
                    }
                },
            },
        )
        check_response(response, step='samples_per_upload')
        buckets = response.json()['aggregations']['per_upload']['terms']['data']
        return {b['value']: b['count'] for b in buckets}

    async def delete_input_collection(
        self, client: httpx.AsyncClient, upload_id: str
    ) -> None:
        """The whole upload: a collection is one upload."""
        await delete_upload(client, upload_id)

    async def create_input_collection(
        self, client: httpx.AsyncClient, name: str, description: str = ''
    ) -> EntryHandle:
        """`description` is the schema's one free field: a sheet collection
        keeps the uploaded file's name there."""
        upload_id = await create_upload(client, upload_name=name)
        data = {
            'm_def': INPUT_COLLECTION_M_DEF,
            'name': name,
            'datetime': _utc_now_iso(),
        }
        if description:
            data['description'] = description
        await self.writer.write_archive(
            client, upload_id, EXPERIMENT_MAINFILE, {'data': data}
        )
        return EntryHandle(
            upload_id=upload_id,
            entry_id=generate_entry_id(upload_id, EXPERIMENT_MAINFILE),
        )

    async def rename_input_collection(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
        name: str,
    ) -> InputCollectionSummary:
        """The collection's `name` (what the list shows) and the upload's.

        The upload's name goes first: should the entry's write fail, the
        page still shows the name it has. The entry write waits out the
        reprocessing, so a list read right after sees the new name.
        """
        name = ' '.join(name.split())
        if not name:
            raise NomadAPIError(
                HTTPStatus.BAD_REQUEST, 'a name is needed', step='rename'
            )
        mainfile = await self.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        async with self._collection_lock(upload_id, mainfile):
            await self.writer.edit_upload_name(client, upload_id, name)
            archive = await self.writer.read_archive(
                client, upload_id, mainfile, wait=False
            )
            data = archive.get('data')
            if not isinstance(data, dict):
                raise NomadAPIError(
                    HTTPStatus.NOT_FOUND,
                    f'entry {collection_entry_id} has no data to name',
                    step='rename',
                )
            data['name'] = name
            archive['data'] = data
            await self._write_input(client, upload_id, mainfile, archive)
        # no `created`: the page keeps the list's, and a query after two
        # successful writes would only be one more thing to fail
        return InputCollectionSummary(
            upload_id=upload_id, entry_id=collection_entry_id, name=name
        )

    async def add_written_note(  # noqa: PLR0913
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        text: str,
        collection_entry_id: str,
        *,
        by: str,
        label: str = '',
    ) -> EntryHandle:
        """Add a WrittenNote at a timestamped mainfile.

        collection_entry_id names the exact InputCollection entry the
        note is attached to (an upload can hold more than one).
        """
        mainfile = f'note_{_utc_now_stamp()}.archive.json'
        note = _Note(text=text, label=label, mainfile=mainfile, by=by)
        return await self._add_note(client, upload_id, note, collection_entry_id)

    async def _add_note(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        note: '_Note',
        collection_entry_id: str,
    ) -> EntryHandle:
        """Create the WrittenNote entry and reference it from the collection."""
        collection_mainfile = await self.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        data = {
            'm_def': WRITTEN_NOTE_M_DEF,
            'name': note.label or 'note',
            'datetime': _utc_now_iso(),
            'label': note.label,
        }
        _set_text(data, note.text, source=USER_SOURCE, by=note.by)
        await self.writer.write_archive(
            client, upload_id, note.mainfile, {'data': data}
        )
        handle = EntryHandle(
            upload_id=upload_id,
            entry_id=generate_entry_id(upload_id, note.mainfile),
        )
        await self._append_to_collection(
            client, upload_id, 'notes', handle.entry_id, collection_mainfile
        )
        return handle

    async def add_audio(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        upload: AudioUpload,
        collection_entry_id: str,
    ) -> EntryHandle:
        """Add a recording to an experiment.

        sand writes the AudioInput companion archive itself (raw_audio,
        datetime, label, and the live transcript if any) and uploads it
        together with the audio in ONE request, so NOMAD processes both in
        the same run: the voice-eln parser skips the existing companion,
        and its normalizer starts the transcription only when no text is
        a model's, with the audio already present. sand never patches the
        companion after the transcription started, so nothing races with
        the transcription writing its result (issue #67).
        """

        mainfile = await self.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        await self.writer.read_archive(client, upload_id, mainfile)

        # Timestamp prefix: recordings all arrive as e.g. 'recording.webm',
        # and a second file with the same name would overwrite the first.
        stored_name = f'{_utc_now_stamp()}_{posixpath.basename(upload.filename)}'
        companion = f'{stored_name}.archive.json'
        now = _utc_now_iso()
        data = {'m_def': AUDIO_INPUT_M_DEF, 'raw_audio': stored_name, 'datetime': now}
        if upload.label.strip():
            data['label'] = upload.label.strip()
        if upload.live:
            live = upload.live
            _set_text(data, live.text, source=live.model, by=live.by)
            data['transcription_status'] = 'COMPLETED'
            data['transcription_meta'] = {'transcribed_at': now}

        await self.writer.upload_raw_files(
            client,
            upload_id,
            [
                (companion, json.dumps({'data': data}).encode(), 'application/json'),
                (stored_name, upload.audio, 'application/octet-stream'),
            ],
        )

        entry_id = generate_entry_id(upload_id, companion)
        await self._append_to_collection(
            client, upload_id, 'audios', entry_id, mainfile
        )
        return EntryHandle(upload_id=upload_id, entry_id=entry_id)

    async def collect_inputs(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
    ) -> list[CollectedInput]:
        """All inputs of an experiment's collection, as one ordered list.

        Ordered by the entry's datetime, the time the input was made.
        Entries without one sort last; ties break by entry id.
        """
        mainfile = await self.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        archive = await self.writer.read_archive(client, upload_id, mainfile)
        data = archive.get('data')
        if not isinstance(data, dict):
            raise NomadAPIError(
                0,
                f'Experiment mainfile {mainfile} has no data section',
                step='collect_inputs',
            )

        targets: list[tuple[str, str]] = []  # (entry_id, kind)
        seen: set[str] = set()
        for kind, field in (('audio', 'audios'), ('note', 'notes')):
            refs = data.get(field)
            for ref in refs if isinstance(refs, list) else []:
                entry_id = entry_id_from_ref(ref)
                if entry_id not in seen:
                    seen.add(entry_id)
                    targets.append((entry_id, kind))

        inputs = await asyncio.gather(
            *(self._fetch_input(client, entry_id, kind) for entry_id, kind in targets)
        )

        def sort_key(item: CollectedInput):
            parsed = _parse_input_datetime(item.datetime)
            return (
                parsed is None,
                parsed.timestamp() if parsed else 0.0,
                item.entry_id,
            )

        return sorted(inputs, key=sort_key)

    async def _fetch_input(
        self, client: httpx.AsyncClient, entry_id: str, kind: str
    ) -> CollectedInput:
        response = await client.get(f'/entries/{entry_id}/archive')
        if response.status_code == HTTPStatus.NOT_FOUND:
            return CollectedInput(
                entry_id=entry_id, kind=kind, text=None, label='', datetime=None
            )
        check_response(response, step='collect_inputs')
        try:
            body = response.json()
        except ValueError:
            body = {}
        # 'or {}' at every level: NOMAD serializes unset sections as null
        section = ((body.get('data') or {}).get('archive') or {}).get('data') or {}

        text = str(section.get('text') or '').strip()
        by_user = _last_version(section).get('source') == USER_SOURCE
        if kind == 'audio' and not by_user:
            # cut on reading: sand is not told when Whisper's text is saved
            text = without_stop(text)
        return CollectedInput(
            entry_id=entry_id,
            kind=kind,
            text=text or None,
            label=str(section.get('label') or ''),
            datetime=section.get('datetime'),
            corrected=kind == 'audio' and bool(text) and by_user,
            status=section.get('transcription_status') if kind == 'audio' else None,
        )

    async def revise_input(  # noqa: PLR0913
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        entry_id: str,
        text: str,
        collection_entry_id: str,
        *,
        by: str,
    ) -> str:
        """Save the text user `by` gave one input; returns its kind. The
        texts before stay in text_versions."""
        async with self._input_lock(entry_id):
            mainfile, archive = await self._locate_input(
                client, upload_id, entry_id, collection_entry_id, step='revise_input'
            )
            section = archive.get('data') or {}
            m_def = str(section.get('m_def') or '')
            if m_def.endswith('AudioInput'):
                kind = 'audio'
            elif m_def.endswith('WrittenNote'):
                kind = 'note'
            else:
                raise NomadAPIError(
                    HTTPStatus.NOT_FOUND,
                    f'entry {entry_id} is not a revisable input',
                    step='revise_input',
                )
            _set_text(section, text, source=USER_SOURCE, by=by)
            archive['data'] = section
            await self._write_input(client, upload_id, mainfile, archive)
            return kind

    async def revise_input_label(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        entry_id: str,
        label: str,
        collection_entry_id: str,
    ) -> str:
        """Set one input's free-text label (empty clears it); returns its kind."""
        async with self._input_lock(entry_id):
            mainfile, archive = await self._locate_input(
                client,
                upload_id,
                entry_id,
                collection_entry_id,
                step='revise_input_label',
            )
            section = archive.get('data') or {}
            m_def = str(section.get('m_def') or '')
            if m_def.endswith('AudioInput'):
                kind = 'audio'
            elif m_def.endswith('WrittenNote'):
                kind = 'note'
            else:
                raise NomadAPIError(
                    HTTPStatus.NOT_FOUND,
                    f'entry {entry_id} is not a revisable input',
                    step='revise_input_label',
                )
            label = label.strip()
            if label:
                section['label'] = label
            else:
                section.pop('label', None)
            archive['data'] = section
            await self._write_input(client, upload_id, mainfile, archive)
            return kind

    async def delete_input(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        entry_id: str,
        collection_entry_id: str,
    ) -> None:
        """Delete one input: its archive, and a recording's audio.

        The collection's reference goes first: if a file delete fails
        after it, the input is gone from the list and only an unreferenced
        file is left, not a reference to a missing entry.
        """
        async with self._input_lock(entry_id):
            mainfile, archive = await self._locate_input(
                client, upload_id, entry_id, collection_entry_id, step='delete_input'
            )
            section = archive.get('data') or {}
            m_def = str(section.get('m_def') or '')
            if m_def.endswith('AudioInput'):
                kind = 'audio'
            elif m_def.endswith('WrittenNote'):
                kind = 'note'
            else:
                raise NomadAPIError(
                    HTTPStatus.NOT_FOUND,
                    f'entry {entry_id} is not a deletable input',
                    step='delete_input',
                )

            collection_mainfile = await self.resolve_collection_mainfile(
                client, upload_id, collection_entry_id
            )
            async with self._collection_lock(upload_id, collection_mainfile):
                collection = await self.writer.read_archive(
                    client, upload_id, collection_mainfile
                )
                data = collection.get('data') or {}
                # by entry id: older references are written in other forms
                for field in ('audios', 'notes'):
                    refs = data.get(field)
                    if isinstance(refs, list):
                        data[field] = [
                            r for r in refs if entry_id_from_ref(r) != entry_id
                        ]
                await self.writer.write_archive(
                    client, upload_id, collection_mainfile, collection
                )

            await self.writer.delete_raw_file(client, upload_id, mainfile)
            raw_audio = section.get('raw_audio')
            if kind == 'audio' and raw_audio:
                # relative to the upload, as voice-eln reads it
                await self.writer.delete_raw_file(client, upload_id, raw_audio)

    def _input_lock(self, entry_id: str) -> asyncio.Lock:
        return self._input_locks.setdefault(entry_id, asyncio.Lock())

    def _collection_lock(self, upload_id: str, mainfile: str) -> asyncio.Lock:
        """Taken after an input lock, never before one."""
        return self._collection_locks.setdefault((upload_id, mainfile), asyncio.Lock())

    async def _write_input(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        mainfile: str,
        archive: dict,
    ) -> None:
        """Write a revised input (or the collection) and wait for NOMAD to
        reprocess it, so a list read right after already sees the change."""
        await self.writer.write_archive(client, upload_id, mainfile, archive)
        await self.writer.wait_until_writable(
            client,
            upload_id,
            time.monotonic() + self.writer.write_timeout_s,
            mainfile,
        )

    async def _locate_input(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        entry_id: str,
        collection_entry_id: str,
        step: str,
    ) -> tuple[str, dict]:
        """Mainfile and archive of one input; 404 unless the collection
        references the entry (revisions must stay within the experiment)."""
        collection_mainfile = await self.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        collection = await self.writer.read_archive(
            client, upload_id, collection_mainfile
        )
        data = collection.get('data') or {}
        referenced = {
            entry_id_from_ref(ref)
            for field in ('audios', 'notes')
            for ref in (data.get(field) or [])
        }
        if entry_id not in referenced:
            raise NomadAPIError(
                HTTPStatus.NOT_FOUND,
                f'entry {entry_id} is not an input of this collection',
                step=step,
            )
        mainfile = await entry_mainfile(
            client, upload_id, entry_id, step='find_input_entry'
        )
        archive = await self.writer.read_archive(client, upload_id, mainfile)
        return mainfile, archive

    async def _append_to_collection(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        field: str,
        entry_id: str,
        mainfile: str,
    ) -> None:
        """Reference a new entry from the experiment's InputCollection."""
        async with self._collection_lock(upload_id, mainfile):
            archive = await self.writer.read_archive(client, upload_id, mainfile)
            data = archive.get('data')
            if not isinstance(data, dict):
                raise NomadAPIError(
                    0,
                    f'Experiment mainfile {mainfile} has no data section',
                    step='read_collection',
                )
            refs = data.get(field)
            if not isinstance(refs, list):
                # absent, or explicitly null (NOMAD's "unset" value): start fresh
                refs = []
                data[field] = refs
            ref = entry_ref(upload_id, entry_id)
            if ref not in refs:
                refs.append(ref)
                await self.writer.write_archive(client, upload_id, mainfile, archive)

    async def send_sheet(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
        file_name: str,
        sheet: bytes,
    ) -> EntryHandle:
        """Put the sheet into a new upload of its own, where NOMAD's parsers
        read it into entries, and link the sheet's entry from the
        collection (`derived_entries`). The work upload stays apart: it can
        stay private when the data upload is published.

        Only for a collection that links no upload (`sent_sheet`, waited):
        the upload an earlier send left (`SENDING_FILE`) is deleted first."""
        mainfile = await self.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        sending = await self.take_back_left(client, upload_id, collection_entry_id)
        data_upload_id = await create_upload(
            client, upload_name=posixpath.splitext(file_name)[0]
        )
        try:
            await self.writer.write_json(
                client,
                upload_id,
                SENDING_FILE,
                {**sending, collection_entry_id: data_upload_id},
            )
            await self.writer.upload_raw_file(
                client, data_upload_id, file_name, sheet, XLSX_CONTENT_TYPE
            )
        except (NomadAPIError, httpx.HTTPError) as exc:
            # an upload without its sheet is of no use: take it back. A PUT
            # can also land and time out, and the sheet then is in it
            if await self._take_back(client, data_upload_id):
                if isinstance(exc, NomadAPIError):
                    raise
                raise NomadAPIError(
                    0, f'{exc}; nothing was sent, send again', step='send_sheet'
                ) from exc
            raise NomadAPIError(
                getattr(exc, 'status_code', 0),
                f'{exc}; upload {data_upload_id} may hold the sheet: delete it '
                'before sending again',
                step='send_sheet',
            ) from exc
        sent = EntryHandle(
            upload_id=data_upload_id,
            entry_id=generate_entry_id(data_upload_id, file_name),
        )
        try:
            async with self._collection_lock(upload_id, mainfile):
                archive = await self.writer.read_archive(client, upload_id, mainfile)
                data = archive.get('data')
                if not isinstance(data, dict):
                    raise NomadAPIError(
                        0,
                        f'Experiment mainfile {mainfile} has no data section',
                        step='read_collection',
                    )
                data['derived_entries'] = [entry_ref(sent.upload_id, sent.entry_id)]
                await self._write_input(client, upload_id, mainfile, archive)
        except (NomadAPIError, httpx.HTTPError) as exc:
            await self._unsend(client, upload_id, mainfile, sent, exc)
        return sent

    async def upload_published(
        self, client: httpx.AsyncClient, upload_id: str
    ) -> bool | None:
        """None if the upload is gone."""
        response = await client.get(f'/uploads/{upload_id}')
        if response.status_code == HTTPStatus.NOT_FOUND:
            return None
        check_response(response, step='upload_published')
        return bool(response.json().get('data', {}).get('published'))

    async def resend_sheet(
        self, client: httpx.AsyncClient, sent: EntryHandle, file_name: str, sheet: bytes
    ) -> None:
        """Replace the sent sheet (`send_sheet`) in its upload; NOMAD's
        parsers read it again."""
        await self.writer.upload_raw_file(
            client, sent.upload_id, file_name, sheet, XLSX_CONTENT_TYPE
        )

    async def take_back_left(
        self, client: httpx.AsyncClient, upload_id: str, collection_entry_id: str
    ) -> dict:
        """Delete the upload an earlier send of this collection left
        (`SENDING_FILE`); returns the record. Only for a collection that
        links no upload."""
        sending = await self.writer.read_json(client, upload_id, SENDING_FILE) or {}
        left = sending.get(collection_entry_id)
        if left and not await self._take_back(client, left):
            raise NomadAPIError(
                HTTPStatus.CONFLICT,
                f'an earlier send left upload {left}, not linked to this sheet: '
                'delete it before sending again',
                step='send_sheet',
            )
        return sending

    async def _unsend(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        mainfile: str,
        sent: EntryHandle,
        error: Exception,
    ) -> None:
        """After the link failed: fine if it landed all the same (a write
        that timed out). Else the unlinked upload goes, or a second send
        would put the same samples into NOMAD twice."""
        status = getattr(error, 'status_code', 0)
        try:
            # waits until the upload is idle: a timed-out write lands first
            archive = await self.writer.read_archive(client, upload_id, mainfile)
        except (NomadAPIError, httpx.HTTPError):
            # deleting a linked upload would leave a link to nothing
            raise NomadAPIError(
                status,
                f'{error}; the sheet is in upload {sent.upload_id}, maybe not '
                'linked to this sheet: open this sheet again to see. If it is '
                'not, send again: that upload is deleted first',
                step='link_sent_sheet',
            ) from error
        if _sent_in(archive) == sent:
            return
        if await self._take_back(client, sent.upload_id):
            raise NomadAPIError(
                status, f'{error}; nothing was sent, send again', step='link_sent_sheet'
            ) from error
        raise NomadAPIError(
            status,
            f'{error}; the sheet is in upload {sent.upload_id} but not linked '
            'to this sheet: send again, that upload is deleted first',
            step='link_sent_sheet',
        ) from error

    async def _take_back(self, client: httpx.AsyncClient, data_upload_id: str) -> bool:
        """Delete a data upload; False if it stays."""
        try:
            # NOMAD refuses to delete while it parses the sheet
            await self.writer.wait_until_writable(
                client,
                data_upload_id,
                time.monotonic() + self.writer.write_timeout_s,
                'the sent sheet',
            )
            await delete_upload(client, data_upload_id)
        except NomadAPIError as exc:
            return exc.status_code == HTTPStatus.NOT_FOUND  # gone already
        except httpx.HTTPError:
            return False
        return True

    async def lab_ids_in_use(
        self, client: httpx.AsyncClient, lab_ids: list[str]
    ) -> list[str]:
        """Those of `lab_ids` an entry has already. Searched as NOMAD's
        parsers look a sample up by its Nomad ID (owner 'all': published
        ones under embargo too), where a second sample of that ID leaves
        its measurements without a sample."""
        wanted = set(lab_ids)
        used: set[str] = set()
        page_after_value = None
        while wanted:
            pagination: dict = {'page_size': 100}
            if page_after_value:
                pagination['page_after_value'] = page_after_value
            response = await client.post(
                '/entries/query',
                json={
                    'owner': 'all',
                    'query': {'results.eln.lab_ids:any': sorted(wanted)},
                    'required': {'include': ['results.eln.lab_ids']},
                    'pagination': pagination,
                },
            )
            check_response(response, step='lab_ids_in_use')
            body = response.json()
            page = body.get('data', [])
            for entry in page:
                eln = (entry.get('results') or {}).get('eln') or {}
                used |= wanted & set(eln.get('lab_ids') or [])
            page_after_value = body.get('pagination', {}).get('next_page_after_value')
            if not page_after_value or not page or used == wanted:
                break
        return [i for i in lab_ids if i in used]

    async def sent_sheet(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
        *,
        wait: bool = False,
    ) -> EntryHandle | None:
        """Where the sheet was sent (`send_sheet`), None if not yet.
        `wait`: once the upload is idle, so a link written by a send that
        timed out has landed."""
        mainfile = await self.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        archive = await self.writer.read_archive(client, upload_id, mainfile, wait=wait)
        return _sent_in(archive)

    async def input_collection_name(
        self, client: httpx.AsyncClient, upload_id: str, collection_entry_id: str
    ) -> str:
        name = await self._collection_field(
            client, upload_id, collection_entry_id, 'name'
        )
        return name or 'experiment'

    async def input_collection_description(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
        *,
        wait: bool = True,
    ) -> str:
        """`wait=False`: read at once, without waiting out processing that
        other writes to the upload set off (a download must not)."""
        return await self._collection_field(
            client, upload_id, collection_entry_id, 'description', wait=wait
        )

    async def _collection_field(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
        field: str,
        *,
        wait: bool = True,
    ) -> str:
        mainfile = await self.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        archive = await self.writer.read_archive(client, upload_id, mainfile, wait=wait)
        data = archive.get('data')
        value = data.get(field) if isinstance(data, dict) else None
        return str(value).strip() if value else ''

    async def resolve_collection_mainfile(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
    ) -> str:
        """return mainfile path"""
        if collection_entry_id == generate_entry_id(upload_id, EXPERIMENT_MAINFILE):
            return EXPERIMENT_MAINFILE
        return await entry_mainfile(
            client, upload_id, collection_entry_id, step='find_collection'
        )


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _utc_now_stamp() -> str:
    # the random part: two files made in one microsecond must not share a name
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    return f'{stamp}_{uuid.uuid4().hex[:8]}'
