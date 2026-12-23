"""An experiment's inputs: its recordings and notes. Added, read as one
list in the order they were made, revised, deleted. A recording's audio is
turned into an AudioInput entry by the nomad-voice-eln parser and
transcribed inside NOMAD."""

import asyncio
import json
import posixpath
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus

import httpx
from nomad.utils import generate_entry_id

from sand.services.input_collections import (
    EntryHandle,
    InputCollectionsService,
    utc_now_iso,
)
from sand.services.marks import mark_stop, unmarked
from sand.services.nomad_api import (
    NomadAPIError,
    check_response,
    entry_id_from_ref,
    entry_mainfile,
    entry_ref,
)

WRITTEN_NOTE_M_DEF = 'nomad_voice_eln.schema_packages.schema_package.WrittenNote'
AUDIO_INPUT_M_DEF = 'nomad_voice_eln.schema_packages.schema_package.AudioInput'
# voice-eln's source of a text version a person wrote; else a model's name
USER_SOURCE = 'user'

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
        versions.append({'text': before, 'source': USER_SOURCE, 'at': utc_now_iso()})
    versions.append({'text': text, 'source': source, 'by': by, 'at': utc_now_iso()})
    section['text'] = text
    section['text_versions'] = versions


MARKED_SOURCE = 'sand/marked'  # the version with what was said to sand marked


@dataclass(frozen=True)
class LiveTranscript:
    text: str  # as transcribed
    model: str
    by: str  # user id
    marked: str = ''  # with «…» around what was said to sand; '' = as text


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


class InputsService:
    def __init__(self, collections: InputCollectionsService) -> None:
        # the experiment's upload: its files, and its collection, which
        # links the inputs
        self._collections = collections
        self._writer = collections.writer
        # Revisions read-modify-write the whole input archive; concurrent
        # ones on the same entry (a label edit and a text save) would drop
        # each other's change. Per-process only: enough for one app worker.
        self._input_locks: dict[str, asyncio.Lock] = {}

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
        collection_mainfile = await self._collections.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        data = {
            'm_def': WRITTEN_NOTE_M_DEF,
            'name': note.label or 'note',
            'datetime': utc_now_iso(),
            'label': note.label,
        }
        _set_text(data, note.text, source=USER_SOURCE, by=note.by)
        await self._writer.write_archive(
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

        mainfile = await self._collections.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        await self._writer.read_archive(client, upload_id, mainfile)

        # Timestamp prefix: recordings all arrive as e.g. 'recording.webm',
        # and a second file with the same name would overwrite the first.
        stored_name = f'{_utc_now_stamp()}_{posixpath.basename(upload.filename)}'
        companion = f'{stored_name}.archive.json'
        now = utc_now_iso()
        data = {'m_def': AUDIO_INPUT_M_DEF, 'raw_audio': stored_name, 'datetime': now}
        if upload.label.strip():
            data['label'] = upload.label.strip()
        if upload.live:
            live = upload.live
            _set_text(data, live.text, source=live.model, by=live.by)
            if live.marked and live.marked != live.text:
                # the current text: what the user reads, what the model gets
                _set_text(data, live.marked, source=MARKED_SOURCE, by=live.by)
            data['transcription_status'] = 'COMPLETED'
            data['transcription_meta'] = {'transcribed_at': now}

        await self._writer.upload_raw_files(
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
        mainfile = await self._collections.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        archive = await self._writer.read_archive(client, upload_id, mainfile)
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
            # marked on reading: sand is not told when Whisper's text is saved
            text = mark_stop(text)
            if not unmarked(text):
                text = ''  # only the stop command: nothing was said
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
            await self._collections.write_and_wait(client, upload_id, mainfile, archive)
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
            await self._collections.write_and_wait(client, upload_id, mainfile, archive)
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

            collection_mainfile = await self._collections.resolve_collection_mainfile(
                client, upload_id, collection_entry_id
            )
            async with self._collections.collection_lock(
                upload_id, collection_mainfile
            ):
                collection = await self._writer.read_archive(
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
                await self._writer.write_archive(
                    client, upload_id, collection_mainfile, collection
                )

            await self._writer.delete_raw_file(client, upload_id, mainfile)
            raw_audio = section.get('raw_audio')
            if kind == 'audio' and raw_audio:
                # relative to the upload, as voice-eln reads it
                await self._writer.delete_raw_file(client, upload_id, raw_audio)

    def _input_lock(self, entry_id: str) -> asyncio.Lock:
        return self._input_locks.setdefault(entry_id, asyncio.Lock())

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
        collection_mainfile = await self._collections.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        collection = await self._writer.read_archive(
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
        archive = await self._writer.read_archive(client, upload_id, mainfile)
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
        async with self._collections.collection_lock(upload_id, mainfile):
            archive = await self._writer.read_archive(client, upload_id, mainfile)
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
                await self._writer.write_archive(client, upload_id, mainfile, archive)


def _utc_now_stamp() -> str:
    # the random part: two files made in one microsecond must not share a name
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    return f'{stamp}_{uuid.uuid4().hex[:8]}'
