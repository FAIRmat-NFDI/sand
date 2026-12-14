import asyncio
import json
from datetime import datetime, timezone
from pathlib import PurePath
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request, Response, UploadFile

from sand import feedback
from sand.apis.deps import get_bearer_token
from sand.models.input_collections import (
    BatchListResponse,
    BatchModel,
    ConfirmEditsRequest,
    ConfirmEditsResponse,
    CreateNoteRequest,
    FeedbackRequest,
    FeedbackResponse,
    FromBatchRequest,
    InputCollectionListResponse,
    InputCollectionResponse,
    InputCollectionSummaryModel,
    InputItemModel,
    InputListResponse,
    JobResponse,
    OriginModel,
    RenameRequest,
    ReviseInputRequest,
    ReviseInputResponse,
    ReviseLabelRequest,
    RoundRequest,
    RoundResponse,
    SentSheetModel,
)
from sand.services.nomad_api import (
    XLSX_CONTENT_TYPE,
    NomadAPIError,
    NomadAuthError,
    check_response,
    entry_mainfile,
)
from sand.services.voice_eln import (
    AUDIO_EXTENSIONS,
    AudioUpload,
    EntryHandle,
    VoiceElnService,
    normalize_audio_filename,
)
from sand.sheet_edit import catalog, changelog, view
from sand.sheet_edit.session import (
    CHANGELOG_FILE,
    CHECKPOINT_FILE,
    CONFIRMATIONS_FILE,
    COPIED_FROM_FILE,
    FINAL_FILE,
    ORIGINAL_FILE,
    REJECTIONS_FILE,
    SENT_FILE,
    STATUS_FILE,
    Confirmation,
    confirmations_json,
    load_confirmations,
    read_checkpoint,
    read_confirmations,
    read_rejections,
)
from sand.sheet_edit.workbook import ingest_problems, sha256

router = APIRouter()

# Keep in sync with MAX_UPLOAD_SIZE in apis/static/record.js.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

CLIENT_ERROR_STATUSES = (400, 404, 409)
LOCKED = 'confirmed with Confirm all; Reset all to change it'
JSON_TYPE = 'application/json'


def _voice_service(request: Request) -> VoiceElnService:
    return request.app.state.voice_eln


def _http_error(exc: NomadAPIError) -> HTTPException:
    if isinstance(exc, NomadAuthError):
        return HTTPException(status_code=401, detail=_nomad_detail(exc))
    if exc.status_code in CLIENT_ERROR_STATUSES:
        return HTTPException(status_code=exc.status_code, detail=_nomad_detail(exc))
    return HTTPException(status_code=502, detail=str(exc))


def _nomad_detail(exc: NomadAPIError) -> str:
    """The human-readable message: NOMAD errors carry a raw JSON body."""
    try:
        body = json.loads(exc.detail)
    except ValueError:
        return exc.detail
    if isinstance(body, dict) and isinstance(body.get('detail'), str):
        return body['detail']
    return exc.detail


async def _read_upload(file: UploadFile) -> bytes:
    buf = bytearray()
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail='File too large (max 25 MB)')
    if not buf:
        raise HTTPException(status_code=400, detail='Uploaded file is empty')
    return bytes(buf)


# A crashed worker can leave a non-terminal status behind; after this long
# without an update the guard stops trusting it and allows a fresh start.
STALE_JOB_S = 30 * 60

# Serializes check-then-start per upload within this process, and the
# 'starting' reservation snapshot covers the window until the workflow's
# first own snapshot. A multi-process deployment could still race in the
# instant between two processes' checks - accepted for the lab scale.
_upload_locks: dict[str, asyncio.Lock] = {}


def _upload_lock(upload_id: str) -> asyncio.Lock:
    """For every read-then-write of one of the upload's files."""
    lock = _upload_locks.get(upload_id)
    if lock is None:
        lock = _upload_locks[upload_id] = asyncio.Lock()
    return lock


def _job_running(status: dict | None) -> bool:
    """NOMAD picks the workflow id, so a duplicate cannot be rejected
    there: the status file is the guard. Any collection's job counts: the
    edit job's files are the upload's, not a collection's."""
    if not status:
        return False
    if status.get('phase') in ('completed', 'failed'):
        return False
    updated = status.get('updated_at')
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(updated)
    except (TypeError, ValueError):
        return False
    return age.total_seconds() < STALE_JOB_S


def _not_while_running(status: dict | None, then: str) -> None:
    if _job_running(status):
        raise HTTPException(
            status_code=409, detail=f'the updates are being read; {then}'
        )


def _reservation(collection_entry_id: str, phase: str, **fields) -> dict:
    """A status written by the API: visible to any check until the
    workflow's first own snapshot replaces it."""
    return {
        'job_id': 'starting',
        'phase': phase,
        'collection_entry_id': collection_entry_id,
        'updated_at': datetime.now(timezone.utc).isoformat(),
        **fields,
    }


async def _me(client) -> dict:
    me = await client.get('/users/me')
    check_response(me, step='whoami')
    return me.json()


def _name(me: dict) -> str:
    """Who a decision or report is by."""
    return me.get('username') or me.get('name') or me['user_id']


async def _user_id(client) -> str:
    return (await _me(client))['user_id']


async def _start_action(action_id: str, data) -> str:
    # the async variant: the sync one blocks the API event loop while
    # it sets up its Mongo/Temporal infrastructure
    from nomad.actions.manager import start_action_async

    return await start_action_async(action_id=action_id, data=data)


async def _release_reservation(
    voice: VoiceElnService, token: str, upload_id: str, file: str, status: dict
) -> None:
    """A start that failed must not block retries until the staleness
    timeout; a NOMAD error here is secondary to the one being reported.
    Accepted: a start that raised after Temporal did create the workflow
    opens the guard while that job runs."""
    try:
        async with voice.build_client(token) as client:
            await voice.writer.write_json(client, upload_id, file, status)
    except NomadAPIError:
        pass


def _entry_response(voice: VoiceElnService, upload_id: str, entry_id: str) -> dict:
    return {
        'upload_id': upload_id,
        'entry_id': entry_id,
        'entry_url': voice.entry_url(upload_id, entry_id),
    }


@router.get('/batches', response_model=BatchListResponse)
async def list_batches(request: Request) -> BatchListResponse:
    """The user's batch sheets in NOMAD (`VoiceElnService.list_batches`)."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            batches = await voice.list_batches(client)
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return BatchListResponse(
        batches=[
            BatchModel(
                upload_id=b.upload_id,
                entry_id=b.entry_id,
                name=b.name,
                created=b.created,
                published=b.published,
                samples=b.samples,
                state=b.state,
                upload_url=voice.upload_url(b.upload_id),
            )
            for b in batches
        ]
    )


@router.get('/input-collections', response_model=InputCollectionListResponse)
async def list_input_collections(request: Request) -> InputCollectionListResponse:
    """The user's unpublished experiments (InputCollection entries)."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            input_collections = await voice.list_input_collections(client)
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return InputCollectionListResponse(
        input_collections=[
            InputCollectionSummaryModel(
                name=e.name,
                created=e.created,
                **_entry_response(voice, e.upload_id, e.entry_id),
            )
            for e in input_collections
        ]
    )


@router.patch(
    '/input-collections/{upload_id}/name',
    response_model=InputCollectionSummaryModel,
    # the service does not read `created` back: left out, not null, so
    # the page keeps the list's
    response_model_exclude_none=True,
)
async def rename_input_collection(
    upload_id: str,
    body: RenameRequest,
    request: Request,
    collection_entry_id: str,
) -> InputCollectionSummaryModel:
    """Rename a sheet: the collection's name, which the list shows,
    and the upload's name in NOMAD. Blank is refused. The answer has no
    `created`: the page keeps the list's."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    name = ' '.join(body.name.split())
    if not name:
        raise HTTPException(status_code=400, detail='Give the sheet a name')

    try:
        async with voice.build_client(token) as client:
            renamed = await voice.rename_input_collection(
                client, upload_id, collection_entry_id, name
            )
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return InputCollectionSummaryModel(
        name=renamed.name,
        created=renamed.created,
        **_entry_response(voice, upload_id, collection_entry_id),
    )


@router.post(
    '/input-collections/from-sheet',
    response_model=InputCollectionSummaryModel,
    status_code=201,
)
async def create_sheet_input_collection(
    file: UploadFile,
    request: Request,
    *,
    name: str = Form(''),
) -> InputCollectionSummaryModel:
    """A sheet's collection: the uploaded lab sheet is the edit job's
    original, stored unchanged.

    A sheet the ingest checks refuse is refused before anything is
    created; the problems are the user's to fix and come back verbatim
    under `detail.problems`. The name defaults to the file's.
    """
    voice = _voice_service(request)
    token = get_bearer_token(request)

    xlsx = await _read_upload(file)
    # openpyxl work in a thread: a large sheet must not stall the API
    problems = await asyncio.to_thread(ingest_problems, xlsx)
    if problems:
        raise HTTPException(status_code=422, detail={'problems': problems})
    file_name = PurePath(file.filename or '').name
    name = name.strip() or PurePath(file_name).stem or 'sheet'

    try:
        async with voice.build_client(token) as client:
            result = await _new_sheet(
                client,
                voice,
                name,
                file_name,
                [(ORIGINAL_FILE, xlsx, XLSX_CONTENT_TYPE)],
            )
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return _new_sheet_model(voice, name, result)


@router.post(
    '/input-collections/from-batch',
    response_model=InputCollectionSummaryModel,
    status_code=201,
)
async def create_sheet_from_batch(
    body: FromBatchRequest, request: Request
) -> InputCollectionSummaryModel:
    """A new sheet whose original is a copy of a batch sheet in NOMAD
    (`list_batches`), published or not; the batch stays as it is. Checked
    and refused as an uploaded sheet is."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            # any entry the user can see: a colleague's published batch too
            mainfile = await entry_mainfile(
                client, body.upload_id, body.entry_id, step='batch_sheet'
            )
            # a published upload is read-only: wait=False reads it as it is
            xlsx = await voice.writer.read_raw_file(
                client, body.upload_id, mainfile, wait=False
            )
            if xlsx is None:
                raise HTTPException(
                    status_code=404, detail=f'{mainfile} is not in its upload any more'
                )
            problems = await asyncio.to_thread(ingest_problems, xlsx)
            if problems:
                raise HTTPException(status_code=422, detail={'problems': problems})
            file_name = PurePath(mainfile).name
            batch = PurePath(file_name).stem
            name = body.name.strip() or f'{batch} (copy)'
            origin = {
                'upload_id': body.upload_id,
                'entry_id': body.entry_id,
                'name': batch,
            }
            result = await _new_sheet(
                client,
                voice,
                name,
                file_name,
                [
                    (ORIGINAL_FILE, xlsx, XLSX_CONTENT_TYPE),
                    (COPIED_FROM_FILE, _json(origin), JSON_TYPE),
                ],
            )
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return _new_sheet_model(voice, name, result)


async def _new_sheet(
    client,
    voice: VoiceElnService,
    name: str,
    file_name: str,
    files: list[tuple[str, bytes, str]],
) -> EntryHandle:
    """A collection with its sheet_edit/ files (the original, unchanged,
    among them), in one write; all of it or nothing."""
    directory = ORIGINAL_FILE.rpartition('/')[0]
    if any(path.rpartition('/')[0] != directory for path, _, _ in files):
        raise ValueError(f'_new_sheet writes files of {directory}/ only')
    # the file's name is the original's download name later
    result = await voice.create_input_collection(client, name, description=file_name)
    try:
        await voice.writer.upload_raw_files(
            client,
            result.upload_id,
            [
                (path.rpartition('/')[2], content, ctype)
                for path, content, ctype in files
            ],
            directory=directory,
        )
    except NomadAPIError as exc:
        # without its sheet the collection's edit job can only fail: take
        # it back
        try:
            await voice.delete_input_collection(client, result.upload_id)
        except NomadAPIError:
            raise HTTPException(
                status_code=502,
                detail=f'{_nomad_detail(exc)}; the half-made sheet '
                f'{result.upload_id} could not be removed either',
            ) from exc
        raise
    return result


def _new_sheet_model(
    voice: VoiceElnService, name: str, result: EntryHandle
) -> InputCollectionSummaryModel:
    return InputCollectionSummaryModel(
        name=name,
        # NOMAD stamps the entry a moment later; the list shows this one
        created=datetime.now(timezone.utc).isoformat(),
        **_entry_response(voice, result.upload_id, result.entry_id),
    )


@router.get('/input-collections/{upload_id}/origin', response_model=OriginModel | None)
async def sheet_origin(upload_id: str, request: Request) -> OriginModel | None:
    """The batch sheet in NOMAD this sheet was copied from, None if it was
    uploaded from a file."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            origin = await voice.writer.read_json(
                client, upload_id, COPIED_FROM_FILE, wait=False
            )
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    keys = ('upload_id', 'entry_id', 'name')
    if origin is None or not all(isinstance(origin.get(k), str) for k in keys):
        return None
    return OriginModel(
        upload_id=origin['upload_id'],
        entry_id=origin['entry_id'],
        name=origin['name'],
        upload_url=voice.upload_url(origin['upload_id']),
    )


@router.get('/input-collections/{upload_id}/sheet-view')
async def sheet_view(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> dict:
    """The sheet as the page shows it (`sheet_edit.view.sheet_view`, plus
    `source` and `sha256` of the file it was built from). Built from the
    edited sheet when the stored sheet and changelog hold together with
    the original by their hashes and the job that wrote them was this
    collection's; from the uploaded sheet otherwise, with a warning
    saying why. Reads do not wait for processing: the page polls this."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            original = await voice.writer.read_raw_file(
                client, upload_id, ORIGINAL_FILE, wait=False
            )
            if original is None:
                raise HTTPException(
                    status_code=404, detail='this sheet was not uploaded here'
                )
            final = await voice.writer.read_raw_file(
                client, upload_id, FINAL_FILE, wait=False
            )
            raw_log = status = None
            if final is not None:
                raw_log = await voice.writer.read_raw_file(
                    client, upload_id, CHANGELOG_FILE, wait=False
                )
                status = await voice.writer.read_json(
                    client, upload_id, STATUS_FILE, wait=False
                )
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    sheet, log = _current_sheet(original, final, raw_log)
    warning = None
    if final is not None and log is None:
        warning = (
            'an edit job is writing the sheet; this is the uploaded sheet'
            if _job_running(status)
            else 'the edited sheet stored with this upload does not match '
            'its changelog; this is the uploaded sheet'
        )
    elif log is not None and (
        status is not None and status.get('collection_entry_id') != collection_entry_id
    ):
        # the sheet files are the upload's; the edits came from another
        # collection's updates, so they are not this sheet's
        sheet, log = original, None
        warning = (
            "another sheet's job wrote this upload's edited sheet; "
            'this is the uploaded sheet'
        )
    built = await asyncio.to_thread(lambda: view.sheet_view(catalog.build(sheet), log))
    if warning:
        built['warnings'].append(warning)
    return {
        'source': 'uploaded' if log is None else 'edited',
        'sha256': sha256(sheet),
        **built,
    }


def _current_sheet(
    original: bytes, final: bytes | None, raw_log: bytes | None
) -> tuple[bytes, changelog.Changelog | None]:
    """The edited sheet with its log when the three files are one
    another's (the log names both by hash), else the original alone."""
    if final is None or raw_log is None:
        return original, None
    try:
        log = changelog.from_json(raw_log.decode())
    except (UnicodeDecodeError, changelog.CheckFailed):
        return original, None
    if (log.original, log.final) != (sha256(original), sha256(final)):
        return original, None
    return final, log


@router.post(
    '/input-collections/{upload_id}/audio', response_model=InputCollectionResponse
)
async def add_audio(  # noqa: PLR0913
    upload_id: str,
    file: UploadFile,
    request: Request,
    collection_entry_id: str,
    *,
    transcript: str | None = Form(None),
    label: str = Form(''),
) -> InputCollectionResponse:
    """Add audio to an InputCollection entry, optionally labeled.

    collection_entry_id names the target collection exactly (an upload
    can hold more than one). `transcript` carries the live transcription
    result when the user chose to store it (the GUI toggle, defaulting
    to the store_live_transcript config): the AudioInput is then created
    pre-transcribed and whisper is skipped. Absent -> the live text was
    display-only and whisper transcribes the audio (issue #47).
    """
    voice = _voice_service(request)
    token = get_bearer_token(request)

    filename = normalize_audio_filename(file.filename or 'audio.m4a')
    if filename is None:
        raise HTTPException(
            status_code=415,
            detail='Unsupported audio format; use one of: '
            + ', '.join(sorted(AUDIO_EXTENSIONS)),
        )

    audio = await _read_upload(file)

    try:
        async with voice.build_client(token) as client:
            result = await voice.add_audio(
                client,
                upload_id,
                AudioUpload(
                    audio=audio,
                    filename=filename,
                    transcript=transcript,
                    stt_model=f'deepgram/{request.app.state.deepgram_model}',
                    label=label,
                ),
                collection_entry_id=collection_entry_id,
            )
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return InputCollectionResponse(
        **_entry_response(voice, result.upload_id, result.entry_id)
    )


@router.post(
    '/input-collections/{upload_id}/notes', response_model=InputCollectionResponse
)
async def add_note(
    upload_id: str,
    body: CreateNoteRequest,
    request: Request,
    collection_entry_id: str,
) -> InputCollectionResponse:
    """Add a typed note (WrittenNote, optionally labeled) to the experiment.

    collection_entry_id names the target collection exactly (an upload
    can hold more than one).
    """
    voice = _voice_service(request)
    token = get_bearer_token(request)

    if not body.text.strip():
        raise HTTPException(status_code=400, detail='Note text is empty')

    try:
        async with voice.build_client(token) as client:
            result = await voice.add_written_note(
                client,
                upload_id,
                body.text,
                collection_entry_id=collection_entry_id,
                label=body.label.strip(),
            )
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return InputCollectionResponse(
        **_entry_response(voice, result.upload_id, result.entry_id)
    )


@router.get('/input-collections/{upload_id}/inputs', response_model=InputListResponse)
async def list_inputs(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> InputListResponse:
    """All of the experiment's inputs, in order."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            inputs = await voice.collect_inputs(
                client, upload_id, collection_entry_id=collection_entry_id
            )
            applied = await _applied_inputs(
                client, voice, upload_id, collection_entry_id
            )
            locked = await _checkpoint(client, voice, upload_id)
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return InputListResponse(
        inputs=[
            InputItemModel(
                entry_id=item.entry_id,
                entry_url=voice.entry_url(upload_id, item.entry_id),
                kind=item.kind,
                label=item.label,
                datetime=item.datetime,
                text=item.text,
                corrected=item.corrected,
                status=item.status,
                applied=item.entry_id in applied,
                locked=item.entry_id in locked,
            )
            for item in inputs
        ]
    )


@router.post(
    '/input-collections/{upload_id}/inputs/{entry_id}/text',
    response_model=ReviseInputResponse,
)
async def revise_input(
    upload_id: str,
    entry_id: str,
    body: ReviseInputRequest,
    request: Request,
    collection_entry_id: str,
) -> ReviseInputResponse:
    """Save a human revision of one input.

    Audio -> corrected_transcript (empty text withdraws the correction,
    the machine transcript stays); note -> the text itself (empty is
    rejected). Only entries referenced by the collection are revisable.
    """
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with _upload_lock(upload_id), voice.build_client(token) as client:
            # first: a revision saved with its old confirmations kept would
            # count as confirmed again if its words were changed back; not
            # for an input the revision is refused on (an empty note)
            await _unlocked(client, voice, upload_id, entry_id)
            item = await _input_of(
                client, voice, upload_id, collection_entry_id, entry_id
            )
            if item is not None and (body.text.strip() or item.kind == 'audio'):
                await _drop_decisions(client, voice, upload_id, entry_id)
            kind = await voice.revise_input(
                client,
                upload_id,
                entry_id,
                body.text,
                collection_entry_id=collection_entry_id,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return ReviseInputResponse(kind=kind)


@router.post(
    '/input-collections/{upload_id}/inputs/{entry_id}/label',
    response_model=ReviseInputResponse,
)
async def revise_input_label(
    upload_id: str,
    entry_id: str,
    body: ReviseLabelRequest,
    request: Request,
    collection_entry_id: str,
) -> ReviseInputResponse:
    """Set the free-text label of one input; empty clears it."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            kind = await voice.revise_input_label(
                client,
                upload_id,
                entry_id,
                body.label,
                collection_entry_id=collection_entry_id,
            )
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return ReviseInputResponse(kind=kind)


@router.delete('/input-collections/{upload_id}/inputs/{entry_id}', status_code=204)
async def delete_input(
    upload_id: str,
    entry_id: str,
    request: Request,
    collection_entry_id: str,
) -> Response:
    """Delete one input: its entry, a recording's audio, and the
    collection's reference to it."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with _upload_lock(upload_id), voice.build_client(token) as client:
            await _unlocked(client, voice, upload_id, entry_id)
            item = await _input_of(
                client, voice, upload_id, collection_entry_id, entry_id
            )
            if item is not None:
                await _drop_decisions(client, voice, upload_id, entry_id)
            await voice.delete_input(
                client,
                upload_id,
                entry_id,
                collection_entry_id=collection_entry_id,
            )
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return Response(status_code=204)


@router.post('/input-collections/{upload_id}/edit-async', response_model=JobResponse)
async def start_edit_async(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> JobResponse:
    """Start the edit job: every input interpreted against the uploaded
    sheet, the confirmed edits written. Poll /edit-status for progress."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    async with _upload_lock(upload_id):
        try:
            async with voice.build_client(token) as client:
                status = await voice.writer.read_json(client, upload_id, STATUS_FILE)
                _not_while_running(status, 'wait for it to finish')
                original = await voice.writer.read_raw_file(
                    client, upload_id, ORIGINAL_FILE
                )
                if original is None:
                    raise HTTPException(
                        status_code=404,
                        detail='no sheet was uploaded here',
                    )
                inputs = await voice.collect_inputs(
                    client, upload_id, collection_entry_id=collection_entry_id
                )
                # with every update deleted, a job still writes the
                # original back over the last job's sheet
                read_before = (
                    status is not None
                    and status.get('collection_entry_id') == collection_entry_id
                    and bool(status.get('inputs'))
                )
                if not inputs and not read_before:
                    raise HTTPException(
                        status_code=422, detail='nothing to apply: add an update first'
                    )
                pending = [i for i in inputs if i.text is None]
                if pending:
                    raise HTTPException(
                        status_code=422,
                        detail=f'{len(pending)} input(s) not transcribed or '
                        'processed yet; try again in a moment',
                    )
                user_id = await _user_id(client)
                # the last run's reports stay shown until the job's own
                # replace them; nothing is decided on them while it starts
                last = status.get('inputs', []) if read_before else []
                await voice.writer.write_json(
                    client,
                    upload_id,
                    STATUS_FILE,
                    _reservation(collection_entry_id, 'starting', inputs=last),
                )
        except NomadAPIError as exc:
            raise _http_error(exc) from exc

        from sand.actions.edit.models import EditInput

        try:
            job_id = await _start_action(
                'sand.actions.edit:edit_action_entry_point',
                EditInput(
                    upload_id=upload_id,
                    user_id=user_id,
                    collection_entry_id=collection_entry_id,
                ),
            )
        except Exception as exc:
            error = f'could not start the edit job: {exc}'
            await _release_reservation(
                voice,
                token,
                upload_id,
                STATUS_FILE,
                _reservation(collection_entry_id, 'failed', error=error, inputs=last),
            )
            raise HTTPException(status_code=502, detail=error) from exc
    return JobResponse(job_id=job_id)


async def _edit_status(
    client, voice: VoiceElnService, upload_id: str, collection_entry_id: str
) -> dict:
    status = await voice.writer.read_json(client, upload_id, STATUS_FILE)
    # the status file is upload-level and an upload can hold several
    # collections: only report a status belonging to the requested one
    if status is None or status.get('collection_entry_id') != collection_entry_id:
        raise HTTPException(status_code=404, detail='no edit job for this sheet yet')
    if status.get('phase') not in ('completed', 'failed') and not _job_running(status):
        # a job that stopped answering (a crashed worker, a reservation
        # whose start never reached Temporal): the page would wait on
        # it forever, so it is reported as the failure it is
        status = {
            **{k: v for k, v in status.items() if k != 'asking'},
            'phase': 'failed',
            'stale': True,
            'error': 'the job stopped: no progress for '
            f'{STALE_JOB_S // 60} minutes; read the updates again',
        }
    confirmed = await _confirmations(client, voice, upload_id)
    rejected = await _rejections(client, voice, upload_id)
    return _with_confirmations(status, confirmed, rejected)


# The decision files. A damaged one is never overwritten: what changes
# them refuses on it (strict), what only shows them reads it as none.


async def _decision_file(  # noqa: PLR0913
    client,
    voice: VoiceElnService,
    upload_id: str,
    *,
    name: str,
    what: str,
    parse,
    strict: bool,
):
    raw = await voice.writer.read_raw_file(client, upload_id, name)
    try:
        return parse(raw)
    except ValueError as why:
        if not strict:
            return None
        raise HTTPException(
            status_code=409, detail=f'{what} file damaged: {why}'
        ) from why


async def _confirmations(
    client, voice: VoiceElnService, upload_id: str, *, strict: bool = False
) -> dict[str, Confirmation] | None:
    return await _decision_file(
        client,
        voice,
        upload_id,
        name=CONFIRMATIONS_FILE,
        what='confirmations',
        parse=lambda raw: load_confirmations(read_confirmations(raw)),
        strict=strict,
    )


async def _rejections(
    client, voice: VoiceElnService, upload_id: str, *, strict: bool = False
) -> dict | None:
    return await _decision_file(
        client,
        voice,
        upload_id,
        name=REJECTIONS_FILE,
        what='rejections',
        parse=read_rejections,
        strict=strict,
    )


async def _checkpoint(
    client, voice: VoiceElnService, upload_id: str, *, strict: bool = False
) -> set[str]:
    """The inputs behind the last Confirm all."""
    locked = await _decision_file(
        client,
        voice,
        upload_id,
        name=CHECKPOINT_FILE,
        what='checkpoint',
        parse=read_checkpoint,
        strict=strict,
    )
    return locked or set()


async def _unlocked(
    client, voice: VoiceElnService, upload_id: str, entry_id: str
) -> None:
    if entry_id in await _checkpoint(client, voice, upload_id, strict=True):
        raise HTTPException(status_code=409, detail=LOCKED)


async def _applied_inputs(
    client, voice: VoiceElnService, upload_id: str, collection_entry_id: str
) -> set[str]:
    """The inputs (entry ids) named by a confirmation that is still one
    of their edits: an earlier input revised or deleted leaves it
    matching nothing once the job read it again. None without this
    collection's status: the upload's sheet is not its. A damaged file
    is read as none here (a listing); the confirm endpoint refuses on it."""
    confirmed = await _confirmations(client, voice, upload_id)
    if confirmed is None:
        return set()
    status = await voice.writer.read_json(client, upload_id, STATUS_FILE)
    if status is None or status.get('collection_entry_id') != collection_entry_id:
        return set()
    # an input a running job has not reported yet counts by its record
    # a held key is not in the sheet (finding T)
    ready = {
        report['entry_id']: _ready_keys(report) - set(report.get('held', []))
        for report in status.get('inputs', [])
    }
    return {c.input for c in _still_matching(confirmed, ready).values()}


def _ready_keys(report: dict) -> set[str]:
    return {edit['key'] for edit in report.get('ready', [])}


def _still_matching(decisions: dict, ready: dict[str, set[str]]) -> dict:
    """The decisions that are still one of their input's edits (`ready`:
    the keys by input); an earlier input revised or deleted leaves one
    matching nothing once read again. An input `ready` has not keeps its
    own."""

    def owner(decision) -> str | None:
        if isinstance(decision, Confirmation):
            return decision.input
        return decision.get('input')

    return {
        key: d
        for key, d in decisions.items()
        if owner(d) not in ready or key in ready[owner(d)]
    }


async def _input_of(
    client,
    voice: VoiceElnService,
    upload_id: str,
    collection_entry_id: str,
    entry_id: str,
):
    """The collection's input of this entry id; None when it is not one
    (the revise or delete that follows refuses it)."""
    inputs = await voice.collect_inputs(
        client, upload_id, collection_entry_id=collection_entry_id
    )
    return next((i for i in inputs if i.entry_id == entry_id), None)


async def _drop_decisions(
    client, voice: VoiceElnService, upload_id: str, entry_id: str
) -> None:
    """Remove the confirmations and rejections of an input that was
    revised or deleted: they were bound to its old words, and words
    changed back must not count as decided again. The next job reads it
    (and every later input, whose sheet before changed) anew. Both files
    are read before either is written: a damaged one changes nothing."""
    confirmed = await _confirmations(client, voice, upload_id, strict=True)
    rejected = await _rejections(client, voice, upload_id, strict=True)
    kept = {key: c for key, c in confirmed.items() if c.input != entry_id}
    if len(kept) < len(confirmed):
        await voice.writer.write_json(
            client, upload_id, CONFIRMATIONS_FILE, confirmations_json(kept)
        )
    still = {key: r for key, r in rejected.items() if r['input'] != entry_id}
    if len(still) < len(rejected):
        await voice.writer.write_json(client, upload_id, REJECTIONS_FILE, still)


def _with_confirmations(
    status: dict, confirmed: dict | None, rejected: dict | None = None
) -> dict:
    """The reports say what the job knew when it ran; a confirmation made
    since shows at once, as `confirmed_since`, one removed since (its
    input revised or deleted) as `unconfirmed_since`: both wait for the
    next run. `held`: confirmed, not written until the inputs above are
    decided (apply.py). `rejected`: the ready edits rejected, never
    written; `rejected_since`, `unrejected_since` as for confirmations.
    `decide_again`: how many decisions of the input match none of its
    edits, because an update above changed what it shows. A damaged
    confirmations file (None) changes nothing the job reported."""
    for report in status.get('inputs', []):
        if not isinstance(report, dict):
            continue
        written = report.get('confirmed', [])
        keys = [edit['key'] for edit in report.get('ready', [])]
        entry_id = report['entry_id']
        if confirmed is None:
            report.update(
                confirmed_since=[],
                unconfirmed_since=[],
                held=[],
                rejected_since=[],
                unrejected_since=[],
                decide_again=0,
                rejected=_rejected(report, keys, rejected),
            )
            continue
        # two inputs of the same words on the same sheet share a key: a
        # confirmation is its own input's
        mine = {key for key, c in confirmed.items() if c.input == entry_id}
        # held: confirmed, waiting for the inputs above; no job writes it
        # before they are decided, so it is not "since"
        held = [key for key in report.get('held', []) if key in mine]
        since = [key for key in keys if key in mine and key not in written + held]
        report['unconfirmed_since'] = [key for key in written if key not in mine]
        report['confirmed'] = [*(k for k in written if k in mine), *held, *since]
        report['held'] = held
        report['confirmed_since'] = since
        # unlike a confirmation, a rejection holds for every input with
        # its key: nothing is written, so two inputs of the same words
        # keep sharing it, and the second would wait for a decision
        # the server refuses
        # a rejection made or taken back since the run changes the preview
        # the inputs after it were read on: they wait for the next run
        known = report.get('rejected', [])
        # a key the run knew as rejected and confirmed since: the inputs
        # after it were read without the edit
        flipped = [key for key in known if key in since]
        # a key this input confirmed is not its rejection, whoever holds one
        known = [key for key in known if key not in mine]
        now = (
            # a damaged rejections file is unknown, not undone: what the
            # run knew stands
            known
            if rejected is None
            else [key for key in keys if key not in mine and key in rejected]
        )
        report['rejected_since'] = [key for key in now if key not in known]
        report['unrejected_since'] = [
            *(key for key in known if key not in now),
            *flipped,
        ]
        report['rejected'] = now
        # only with something to do: edits to decide, or a part to
        # rephrase; an edit the sheet already holds needs nothing
        decided = mine | set(report['rejected'])
        todo = any(key not in decided for key in keys) or any(
            report.get(field) for field in ('unresolved', 'not_applied', 'refused')
        )
        lost = mine - set(keys)
        if rejected is not None:
            lost |= {
                key
                for key, r in rejected.items()
                if isinstance(r, dict) and r.get('input') == entry_id
            } - set(keys)
        report['decide_again'] = todo * len(lost)
    return status


def _rejected(report: dict, keys: list[str], rejected: dict | None) -> list[str]:
    """The report's rejected keys; the run's own list while the file is
    damaged."""
    if rejected is None:
        return [k for k in report.get('rejected', []) if k in keys]
    return [k for k in keys if k in rejected]


def _undecided(report: dict) -> list[str]:
    decided = {*report.get('confirmed', []), *report.get('rejected', [])}
    return [e['key'] for e in report.get('ready', []) if e['key'] not in decided]


def _outdated(status: dict, texts: dict[str, str]) -> set[str]:
    """The inputs (entry ids) whose report is not what the next run will
    read: one whose words changed or that is gone, and every one after it
    or after a decision above the last run did not know that changes the
    sheet they are read on (`_since_last_run`). Of a status with the
    overlay; `texts`: the inputs' words now, by entry id."""
    outdated: set[str] = set()
    stale = False
    for report in status.get('inputs', []):
        if not isinstance(report, dict):
            continue
        entry_id = report.get('entry_id')
        if texts.get(entry_id) != report.get('text'):
            stale = True
        if stale:
            outdated.add(entry_id)
        if _since_last_run(report):
            stale = True
    return outdated


def _since_last_run(report: dict) -> bool:
    """A decision the last run did not know that changes the preview the
    inputs after this one were read on. Not a confirmation: the preview
    already counted the edit."""
    return any(
        report.get(field)
        for field in ('unconfirmed_since', 'rejected_since', 'unrejected_since')
    )


def _not_settled(status: dict, texts: dict[str, str]) -> str | None:
    """Why the reports are not what the next run reads, or None: every
    input read in its words, nothing decided or changed since the last
    run. Of a status with the overlay."""
    reports = [r for r in status.get('inputs', []) if isinstance(r, dict)]
    if any(_since_last_run(r) or r.get('confirmed_since') for r in reports):
        return (
            'decisions were made since the last run; the sheet is being written again'
        )
    read = {r.get('entry_id'): r.get('text') for r in reports}
    if read.keys() - texts.keys():
        return (
            'an update was deleted since the last run; the sheet is being written again'
        )
    # a recording being transcribed has no words yet, and no report
    if any(
        text is None or entry_id not in read or read[entry_id] != text
        for entry_id, text in texts.items()
    ):
        return 'an update is not read yet; wait for it'
    return None


def _not_final(status: dict, texts: dict[str, str]) -> str | None:
    """Why the stored sheet is not the one to download, or None: settled,
    and every edit decided."""
    why = _not_settled(status, texts)
    if why:
        return why
    reports = [r for r in status.get('inputs', []) if isinstance(r, dict)]
    undecided = sum(len(_undecided(r)) for r in reports)
    if undecided:
        return f'decide every edit first: {undecided} waiting for a decision'
    return None


async def _read_edit_status(
    voice: VoiceElnService, token: str, upload_id: str, collection_entry_id: str
) -> dict:
    try:
        async with voice.build_client(token) as client:
            return await _edit_status(client, voice, upload_id, collection_entry_id)
    except NomadAPIError as exc:
        raise _http_error(exc) from exc


@router.get('/input-collections/{upload_id}/edit-status')
async def edit_status(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> dict:
    """The edit job's progress: the status file the workflow writes."""
    return await _read_edit_status(
        _voice_service(request),
        get_bearer_token(request),
        upload_id,
        collection_entry_id,
    )


async def _decidable(  # noqa: PLR0913
    client,
    voice: VoiceElnService,
    upload_id: str,
    collection_entry_id: str,
    *,
    keys: list[str],
    verb: str,
) -> tuple[dict, dict]:
    """The last job's status and, by key, the report each key is a ready
    edit of: a key to confirm must be one, of an input whose words are
    the ones the report read, once every input is read."""
    status = await _edit_status(client, voice, upload_id, collection_entry_id)
    _not_while_running(status, f'{verb} when it has finished')
    if status.get('phase') != 'completed':
        # a failed job's or start's reports are shown, not decided on
        raise HTTPException(
            status_code=409,
            detail=f'the last reading of the updates failed; read them again, then {verb}',
        )
    # a key two inputs share is the first one's: the job writes it
    # there, and the later input's key changes with the sheet
    reports = {}
    for report in status.get('inputs', []):
        for edit in report.get('ready', []):
            reports.setdefault(edit['key'], report)
    unknown = sorted(set(keys) - set(reports))
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f'not a ready edit of the last job: {", ".join(unknown)}',
        )
    # a decision is on the words the report read, and on the sheet the
    # inputs above leave: not on a report the next run reads anew
    inputs = await voice.collect_inputs(
        client, upload_id, collection_entry_id=collection_entry_id
    )
    texts = {i.entry_id: i.text for i in inputs}
    if any(
        texts.get(reports[key].get('entry_id')) != reports[key].get('text')
        for key in keys
    ):
        raise HTTPException(
            status_code=409,
            detail='the words of an input changed since the last run; '
            f'apply the updates again, then {verb}',
        )
    outdated = _outdated(status, texts)
    if any(reports[key].get('entry_id') in outdated for key in keys):
        raise HTTPException(
            status_code=409,
            detail='an update above changed: this one is read again first; '
            f'{verb} it when it is ready',
        )
    why = _not_settled(status, texts)
    if why:
        raise HTTPException(status_code=409, detail=why)
    return status, reports


@router.post(
    '/input-collections/{upload_id}/edits/confirm', response_model=ConfirmEditsResponse
)
async def confirm_edits(
    upload_id: str,
    body: ConfirmEditsRequest,
    request: Request,
    collection_entry_id: str,
) -> ConfirmEditsResponse:
    """Confirm all (#208): the keys are every undecided ready edit of the
    last run, as the page showed them. Only recorded here, with the
    checkpoint that locks the inputs; the next job run writes them into
    the sheet (its answers are cached, so the run costs no model calls).
    An already confirmed key keeps its first record."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    if not body.keys:
        raise HTTPException(status_code=400, detail='no keys to confirm')
    try:
        async with _upload_lock(upload_id), voice.build_client(token) as client:
            status, reports = await _decidable(
                client,
                voice,
                upload_id,
                collection_entry_id,
                keys=body.keys,
                verb='confirm',
            )
            if set(body.keys) != {
                key
                for report in status.get('inputs', [])
                if isinstance(report, dict)
                for key in _undecided(report)
            }:
                # what is confirmed is what the page showed, all of it
                raise HTTPException(
                    status_code=409,
                    detail='the edits changed since they were shown; look at them again',
                )
            confirmed = await _confirmations(client, voice, upload_id, strict=True)
            # a damaged file stops it: what is rejected is not known
            rejected = await _rejections(client, voice, upload_id, strict=True)
            by = _name(await _me(client))
            now = datetime.now(timezone.utc)
            for key in body.keys:
                confirmed.setdefault(
                    key,
                    Confirmation(by=by, at=now, input=reports[key].get('entry_id')),
                )
            # an input confirmed again: its confirmations that match none
            # of its edits (an earlier input changed) are done with
            ready = {
                reports[key]['entry_id']: _ready_keys(reports[key]) for key in body.keys
            }
            confirmed = _still_matching(confirmed, ready)
            await _write_with_checkpoint(
                client,
                voice,
                upload_id,
                status=status,
                confirmed=confirmed,
                by=by,
                now=now,
            )
            await _drop_lost_rejections(client, voice, upload_id, rejected, ready)
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return ConfirmEditsResponse(confirmed=sorted(confirmed))


async def _write_with_checkpoint(  # noqa: PLR0913
    client,
    voice: VoiceElnService,
    upload_id: str,
    *,
    status: dict,
    confirmed: dict[str, Confirmation],
    by: str,
    now: datetime,
) -> None:
    """Confirm all: the confirmations and the inputs it covered (every
    reported one, skipped ones too: #208), locked from now on; one
    request, so neither is stored without the other."""
    covered = await _checkpoint(client, voice, upload_id, strict=True)
    covered |= {
        r['entry_id']
        for r in status.get('inputs', [])
        if isinstance(r, dict) and r.get('entry_id')
    }
    checkpoint = {'inputs': sorted(covered), 'by': by, 'at': now.isoformat()}
    await _write_checked(
        client,
        voice,
        upload_id,
        [
            (CONFIRMATIONS_FILE, confirmations_json(confirmed)),
            (CHECKPOINT_FILE, checkpoint),
        ],
    )


async def _write_checked(
    client, voice: VoiceElnService, upload_id: str, files: list[tuple[str, dict]]
) -> None:
    """Files of sheet_edit/ in one request, read back: NOMAD's PUT only
    queues the update (the reads wait until it is done)."""
    await voice.writer.upload_raw_files(
        client,
        upload_id,
        [
            (name.rpartition('/')[2], _json(payload), JSON_TYPE)
            for name, payload in files
        ],
        directory=CONFIRMATIONS_FILE.rpartition('/')[0],
    )
    for name, payload in files:
        if await voice.writer.read_json(client, upload_id, name) != json.loads(
            _json(payload)
        ):
            raise HTTPException(
                status_code=502, detail=f'NOMAD did not store {name}; try again'
            )


def _json(payload: dict) -> bytes:
    # as write_json writes it
    return json.dumps(payload, ensure_ascii=False).encode()


async def _drop_lost_rejections(
    client, voice: VoiceElnService, upload_id: str, rejected: dict, ready: dict
) -> None:
    """After a confirm: the rejections of the inputs decided that match
    none of their edits, as the confirmations are."""
    kept = _still_matching(rejected, ready)
    if len(kept) < len(rejected):
        await voice.writer.write_json(client, upload_id, REJECTIONS_FILE, kept)


async def _idle(client, voice: VoiceElnService, upload_id: str) -> None:
    """Decisions are taken back between runs: a running job reads them."""
    status = await voice.writer.read_json(client, upload_id, STATUS_FILE)
    _not_while_running(status, 'wait for it')


@router.post('/input-collections/{upload_id}/edits/round', response_model=RoundResponse)
async def decide_round(
    upload_id: str,
    body: RoundRequest,
    request: Request,
    collection_entry_id: str,
) -> RoundResponse:
    """One round (#208): unticked edits rejected, rejected ones ticked
    again, in one write; the page then reads the updates again. Edits of
    the last run, of any input, in any order, also with notes changed in
    the same round: an untick whose edit changes when read again no
    longer applies, and the next round drops it (as every rejection that
    matches no edit of the last run). None behind the last Confirm all."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    keys = [u.key for u in body.reject]
    if not keys and not body.restore:
        raise HTTPException(status_code=400, detail='nothing to decide')
    both = sorted(set(keys) & set(body.restore))
    if both:
        raise HTTPException(
            status_code=400, detail=f'unticked and ticked again: {", ".join(both)}'
        )
    try:
        async with _upload_lock(upload_id), voice.build_client(token) as client:
            await _idle(client, voice, upload_id)
            locked = await _checkpoint(client, voice, upload_id, strict=True)
            rejected = await _rejections(client, voice, upload_id, strict=True)
            status = await _edit_status(client, voice, upload_id, collection_entry_id)
            # a key two inputs share is the first one's, as on confirm
            reports: dict = {}
            for report in status.get('inputs', []):
                for edit in report.get('ready', []) if isinstance(report, dict) else []:
                    reports.setdefault(edit['key'], report)
            not_ready = sorted(set(keys) - set(reports))
            if not_ready:
                raise HTTPException(
                    status_code=422,
                    detail=f'not a ready edit of the last run: {", ".join(not_ready)}',
                )
            confirmed = await _confirmations(client, voice, upload_id, strict=True)
            written = sorted(set(keys) & set(confirmed))
            if written:
                raise HTTPException(
                    status_code=409, detail=f'already confirmed: {", ".join(written)}'
                )
            unknown = sorted(set(body.restore) - set(rejected))
            if unknown:
                raise HTTPException(
                    status_code=422, detail=f'not rejected: {", ".join(unknown)}'
                )
            inputs = [reports[k].get('entry_id') for k in keys] + [
                rejected[k].get('input') for k in body.restore
            ]
            if any(i in locked for i in inputs):
                raise HTTPException(status_code=409, detail=LOCKED)
            by = _name(await _me(client))
            at = datetime.now(timezone.utc).isoformat()
            for key in dict.fromkeys(body.restore):
                del rejected[key]
            for untick in body.reject:
                rejected.setdefault(
                    untick.key,
                    {
                        'by': by,
                        'at': at,
                        'input': reports[untick.key].get('entry_id'),
                        'reason': untick.reason,
                        'meant': untick.meant.strip(),
                        'proposed': feedback.proposed_edit(status, untick.key),
                    },
                )
            rejected = _matching(rejected, status)
            await voice.writer.write_json(client, upload_id, REJECTIONS_FILE, rejected)
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return RoundResponse(rejected=sorted(rejected))


def _matching(rejected: dict, status: dict) -> dict:
    """The rejections still of an edit of their input in the last run; an
    input the run did not report keeps its own."""
    ready = {r['entry_id']: _ready_keys(r) for r in status.get('inputs', [])}
    return _still_matching(rejected, ready)


@router.post('/input-collections/{upload_id}/edits/reset', status_code=204)
async def reset_decisions(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> None:
    """Take back every confirmation and rejection, as if none was made,
    and unlock the inputs behind Confirm all (#203): the confirmations
    and the checkpoint are deleted (absent is none); the rejections are
    emptied, not deleted, until a log keeps them (#201). The original,
    the cache, the status, the final sheet and its changelog stay: the
    job after the reset rewrites the last three."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with _upload_lock(upload_id), voice.build_client(token) as client:
            await _idle(client, voice, upload_id)
            # damaged files are refused, not wiped: they need a look. All
            # are read before any is changed: one damaged changes nothing
            await _confirmations(client, voice, upload_id, strict=True)
            rejected = await _rejections(client, voice, upload_id, strict=True)
            await _checkpoint(client, voice, upload_id, strict=True)
            # a file only when it is there (an empty one too): each
            # request is a NOMAD run. The checkpoint goes last: a reset
            # that fails on the way leaves the inputs locked
            if rejected:
                await voice.writer.write_json(client, upload_id, REJECTIONS_FILE, {})
            for file in (CONFIRMATIONS_FILE, CHECKPOINT_FILE):
                if (
                    await voice.writer.read_raw_file(client, upload_id, file)
                    is not None
                ):
                    await voice.writer.delete_raw_file(client, upload_id, file)
    except NomadAPIError as exc:
        raise _http_error(exc) from exc


@router.get('/input-collections/{upload_id}/original-sheet')
async def download_original_sheet(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> Response:
    """The sheet as uploaded, under the uploaded file's name (kept in the
    collection's description); under the sheet's name with
    "(original)" when that is gone or not a file name any more. Both
    were written at the upload: read at once, a running job's writes
    must not hold this up."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            sheet = await voice.writer.read_raw_file(
                client, upload_id, ORIGINAL_FILE, wait=False
            )
            if sheet is None:
                raise HTTPException(
                    status_code=404,
                    detail='no sheet was uploaded here',
                )
            file_name = await voice.input_collection_description(
                client, upload_id, collection_entry_id, wait=False
            )
            if not file_name.lower().endswith('.xlsx'):
                name = await voice.input_collection_name(
                    client, upload_id, collection_entry_id
                )
                file_name = f'{name} (original).xlsx'
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return Response(
        content=sheet,
        media_type=XLSX_CONTENT_TYPE,
        headers={'Content-Disposition': _attachment(file_name)},
    )


@router.get('/input-collections/{upload_id}/final-sheet')
async def download_final_sheet(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> Response:
    """The sheet as an xlsx download under the sheet's name (`_final_sheet`)."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            sheet = await _final_sheet(client, voice, upload_id, collection_entry_id)
            name = await voice.input_collection_name(
                client, upload_id, collection_entry_id
            )
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return Response(
        content=sheet,
        media_type=XLSX_CONTENT_TYPE,
        headers={'Content-Disposition': _attachment(f'{name}.xlsx')},
    )


@router.get('/input-collections/{upload_id}/sent', response_model=SentSheetModel | None)
async def sent_sheet(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> SentSheetModel | None:
    """Where the sheet was sent to NOMAD; null if not yet."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            sent = await voice.sent_sheet(client, upload_id, collection_entry_id)
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return _sent_model(voice, sent) if sent else None


@router.post(
    '/input-collections/{upload_id}/send',
    response_model=SentSheetModel,
    status_code=201,
)
async def send_sheet(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> SentSheetModel:
    """Send the final sheet (`_final_sheet`) to a new upload as
    '<batch>.xlsx', named as NOMAD's parser names the batch, so the parser
    reads it into entries there. The sheet's own upload keeps the
    recordings, notes and changelog. Refused while a sample's Nomad ID is
    another's, in the sheet or in NOMAD: NOMAD's parsers find samples by
    it. Sent again, it replaces the sheet there (`_sent_before`)."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    try:
        async with _upload_lock(upload_id), voice.build_client(token) as client:
            # waited for: the link of a send that timed out lands first
            sent = await voice.sent_sheet(
                client, upload_id, collection_entry_id, wait=True
            )
            sheet = await _final_sheet(client, voice, upload_id, collection_entry_id)
            built = await asyncio.to_thread(catalog.build, sheet)
            batch = catalog.batch_id(built)
            if not batch or '/' in batch:
                raise HTTPException(
                    status_code=422,
                    detail="the sheet's first Nomad ID names no batch "
                    f'({batch!r}); NOMAD names the batch after it',
                )
            lab_ids = [s.nomad_id for s in built.samples if s.nomad_id]
            twice = sorted({i for i in lab_ids if lab_ids.count(i) > 1})
            if twice:
                raise HTTPException(
                    status_code=422,
                    detail=f'{_some(twice)} {_is(twice)} the Nomad ID of more '
                    'than one sample: each sample needs its own',
                )
            published = (
                await voice.upload_published(client, sent.upload_id) if sent else None
            )
            records = await voice.writer.read_json(client, upload_id, SENT_FILE) or {}
            if published is None:
                # never sent, or its upload deleted in NOMAD: a new one
                sent = None
                file_name, before, new_ids = f'{batch}.xlsx', None, lab_ids
                # first: its samples would count as in NOMAD already
                await voice.take_back_left(client, upload_id, collection_entry_id)
            else:
                if published:
                    raise HTTPException(
                        status_code=409,
                        detail='the batch in NOMAD is published and cannot '
                        f'change: {voice.upload_url(sent.upload_id)}',
                    )
                file_name, before = await _sent_before(
                    client, voice, records.get(collection_entry_id), sent
                )
                old = await asyncio.to_thread(catalog.build, before)
                _same_batch(before, old, sheet, built)
                old_ids = {s.nomad_id for s in old.samples}
                new_ids = [i for i in lab_ids if i not in old_ids]
            used = await voice.lab_ids_in_use(client, new_ids)
            if used:
                raise HTTPException(
                    status_code=409,
                    detail=f"{len(used)} of the sheet's Nomad IDs {_is(used)} "
                    f'in NOMAD already ({_some(used)}): '
                    + (
                        'change the date or the batch name, so the samples get new IDs'
                        if sent is None
                        # the samples sent before must keep theirs (`_same_batch`)
                        else 'give the added samples other IDs'
                    ),
                )
            # recorded before the sheet goes: whatever lands in NOMAD is known
            records[collection_entry_id] = {
                'file_name': file_name,
                'before': sha256(before) if before else None,
                'sent': sha256(sheet),
            }
            await _write_checked(client, voice, upload_id, [(SENT_FILE, records)])
            if sent is None:
                sent = await voice.send_sheet(
                    client, upload_id, collection_entry_id, file_name, sheet
                )
            else:
                # NOMAD has no conditional write: looked at once more, right
                # before, so a change there is lost only within this request
                there = await voice.writer.read_raw_file(
                    client, sent.upload_id, file_name
                )
                if there != before:
                    raise HTTPException(
                        status_code=409,
                        detail='the sheet in NOMAD was changed there just now, '
                        f'so it stays as it is: {voice.upload_url(sent.upload_id)}',
                    )
                await voice.resend_sheet(client, sent, file_name, sheet)
    except NomadAPIError as exc:
        raise _http_error(exc) from exc

    return _sent_model(voice, sent)


async def _sent_before(
    client, voice: VoiceElnService, record: dict | None, sent: EntryHandle
) -> tuple[str, bytes]:
    """The sent sheet's file name and the sheet NOMAD holds, when sand may
    overwrite it: the one sand sent last, or the one before it when that
    send failed (`record`, the collection's in `SENT_FILE`). Not one
    changed in NOMAD since, nor an older one put back there: the samples
    added after it have entries."""
    url = voice.upload_url(sent.upload_id)
    if not isinstance(record, dict) or not record.get('file_name'):
        raise HTTPException(
            status_code=409,
            detail='what was sent is not recorded here, so the sheet in NOMAD '
            f'stays as it is: {url}',
        )
    # waited for: a send or an edit there still on its way lands first
    there = await voice.writer.read_raw_file(
        client, sent.upload_id, record['file_name']
    )
    if there is None:
        raise HTTPException(
            status_code=409,
            detail=f'{record["file_name"]} was deleted from its NOMAD upload. '
            'To send the sheet anew, delete that upload too: '
            f'{url}',
        )
    if sha256(there) not in (record.get('before'), record.get('sent')):
        raise HTTPException(
            status_code=409,
            detail='the sheet in NOMAD was changed there since it was sent, '
            f'so it stays as it is: {url}',
        )
    return record['file_name'], there


def _same_batch(
    before: bytes, old: catalog.Catalog, sheet: bytes, built: catalog.Catalog
) -> None:
    """A sheet sent again must keep its batch and every sample's Nomad
    ID: NOMAD's parser writes an entry per ID and deletes none, so a
    renamed one would stay beside the new one. Samples may be added."""
    if sha256(before) == sha256(sheet):
        raise HTTPException(status_code=409, detail='this sheet is in NOMAD already')
    ids = {s.nomad_id for s in built.samples}
    gone = [s.nomad_id for s in old.samples if s.nomad_id and s.nomad_id not in ids]
    if gone:
        raise HTTPException(
            status_code=409,
            detail=f'{_some(gone)} {_is(gone)} not in the sheet any more: '
            'NOMAD would keep the old entries beside the new ones. Keep '
            'the Nomad IDs to send again',
        )
    if catalog.batch_id(old) != catalog.batch_id(built):
        raise HTTPException(
            status_code=409,
            detail='the batch is named after the first Nomad ID: now '
            f'{catalog.batch_id(built)}, sent as {catalog.batch_id(old)}. '
            'Keep that sample first to send again',
        )


def _is(ids: list[str]) -> str:
    return 'is' if len(ids) == 1 else 'are'


SHOWN_IDS = 3  # Nomad IDs a refusal names; the rest are counted


def _some(ids: list[str]) -> str:
    """'a, b, c and 40 more'"""
    shown = ', '.join(ids[:SHOWN_IDS])
    if len(ids) <= SHOWN_IDS:
        return shown
    return f'{shown} and {len(ids) - SHOWN_IDS} more'


def _sent_model(voice: VoiceElnService, sent: EntryHandle) -> SentSheetModel:
    return SentSheetModel(
        upload_id=sent.upload_id,
        entry_id=sent.entry_id,
        upload_url=voice.upload_url(sent.upload_id),
    )


async def _final_sheet(
    client, voice: VoiceElnService, upload_id: str, collection_entry_id: str
) -> bytes:
    """The sheet the last completed job left (the original plus the
    confirmed edits), once every edit is decided; or the uploaded one
    while there is nothing to read into it. HTTPException otherwise."""
    status = await voice.writer.read_json(client, upload_id, STATUS_FILE)
    if status is not None and (
        status.get('collection_entry_id') != collection_entry_id
    ):
        # the upload's sheet files are another collection's now
        raise HTTPException(
            status_code=409,
            detail="another sheet's job wrote this upload's sheet; run the job again",
        )
    _not_while_running(status, 'wait for it')
    final = (
        await voice.writer.read_raw_file(client, upload_id, FINAL_FILE)
        if status is not None
        else None
    )
    if status is not None and status.get('phase') == 'completed':
        if final is None:
            raise HTTPException(status_code=404, detail='no final sheet stored')
        if sha256(final) != status.get('final'):
            # a file touched by hand
            raise HTTPException(
                status_code=409,
                detail='the stored sheet is not the one the last job '
                'recorded; run the job again',
            )
        confirmed = await _confirmations(client, voice, upload_id)
        rejected = await _rejections(client, voice, upload_id)
        inputs = await voice.collect_inputs(
            client, upload_id, collection_entry_id=collection_entry_id
        )
        why = _not_final(
            _with_confirmations(status, confirmed, rejected),
            {i.entry_id: i.text for i in inputs},
        )
        if why is not None:
            raise HTTPException(status_code=409, detail=why)
        return final
    if final is not None:
        # a failed job after one that wrote: the stored sheet is the
        # earlier job's, and this status cannot vouch for it
        raise HTTPException(
            status_code=409,
            detail='the last edit job did not complete; run it again',
        )
    # no job yet, or a failed or stale first one: the uploaded sheet,
    # unless updates wait to be read into it
    if await voice.collect_inputs(
        client, upload_id, collection_entry_id=collection_entry_id
    ):
        raise HTTPException(status_code=409, detail='the updates are not read yet')
    sheet = await voice.writer.read_raw_file(client, upload_id, ORIGINAL_FILE)
    if sheet is None:
        raise HTTPException(status_code=404, detail='no sheet was uploaded here')
    return sheet


def _attachment(filename: str) -> str:
    """Headers are latin-1: an ASCII fallback plus the real name encoded
    (RFC 6266), so a sheet named in any script downloads."""
    ascii_name = ''.join(
        c if c.isascii() and c.isprintable() and c not in '"\\' else '_'
        for c in filename
    )
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename, safe="")}'


@router.post(
    '/input-collections/{upload_id}/feedback',
    status_code=201,
    response_model=FeedbackResponse,
)
async def send_feedback(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
    body: FeedbackRequest,
) -> FeedbackResponse:
    """Store a "Something's wrong" report in the sheet's upload, with a
    snapshot of what the user saw. With `edit`, the report is about one
    proposed edit; nothing is written to or withheld from the sheet."""
    voice = _voice_service(request)
    token = get_bearer_token(request)

    at = datetime.now(timezone.utc)
    try:
        async with voice.build_client(token) as client:
            me = await _me(client)
            name = inputs = status = confirmed = context_error = None
            try:
                name = await voice.input_collection_name(
                    client, upload_id, collection_entry_id
                )
                inputs = await voice.collect_inputs(
                    client, upload_id, collection_entry_id
                )
                status = await voice.writer.read_json(
                    client, upload_id, STATUS_FILE, wait=False
                )
                # upload-level: it may hold another collection's job
                if status and status.get('collection_entry_id') != collection_entry_id:
                    status = None
                confirmed = await voice.writer.read_json(
                    client, upload_id, CONFIRMATIONS_FILE, wait=False
                )
            except NomadAPIError as exc:
                context_error = str(exc)
            edit = None
            if body.edit is not None:
                edit = {
                    'key': body.edit.key,
                    'reason': body.edit.reason,
                    'confirmed': body.edit.key in (confirmed or {}),
                    'proposed': feedback.proposed_edit(status, body.edit.key),
                }
            report = feedback.report(
                at=at,
                by=_name(me),
                what_wrong=body.what_wrong,
                expected=body.expected,
                page=body.page,
                client={
                    'user_agent': body.user_agent,
                    'recent_errors': body.recent_errors,
                },
                sheet={
                    'upload_id': upload_id,
                    'collection_entry_id': collection_entry_id,
                    'name': name,
                },
                inputs=inputs,
                status=status,
                confirmations=confirmed,
                context_error=context_error,
                edit=edit,
            )
            file = feedback.report_file(at)
            await voice.writer.write_json(client, upload_id, file, report)
    except NomadAPIError as exc:
        raise _http_error(exc) from exc
    return FeedbackResponse(file=file)
