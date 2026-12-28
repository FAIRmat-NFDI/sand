"""A sheet's updates: recordings and notes, added, revised, deleted."""

import json
import logging
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Form, HTTPException, Request, Response, UploadFile

from sand.apis.deps import get_bearer_token
from sand.apis.shared.http import (
    collections_service,
    entry_response,
    http_error,
    inputs_service,
    read_upload,
    sending_service,
    who_am_i,
)
from sand.apis.shared.job_guard import refuse_sent, upload_lock
from sand.apis.shared.sheet_files import (
    LOCKED,
    stored_checkpoint,
    stored_confirmations,
    stored_rejections,
)
from sand.models.input_collections import (
    CreateNoteRequest,
    InputCollectionResponse,
    InputItemModel,
    InputListResponse,
    ReviseInputRequest,
    ReviseInputResponse,
    ReviseLabelRequest,
)
from sand.rules.decisions import ready_keys, still_matching, with_confirmations
from sand.rules.final_sheet import busy, not_ready
from sand.rules.job_status import Status, is_of, reports
from sand.services.inputs import (
    AUDIO_EXTENSIONS,
    AudioUpload,
    InputsService,
    LiveTranscript,
    normalize_audio_filename,
)
from sand.services.marks import Utterance, mark, mark_stop, unmarked
from sand.services.nomad_api import NomadAPIError
from sand.sheet_edit.events import assistant_event
from sand.sheet_edit.session import (
    Confirmation,
    confirmations_json,
)
from sand.sheet_store import SheetStore

router = APIRouter()
logger = logging.getLogger(__name__)


def _taken_utterances(log: dict | None) -> list[Utterance]:
    """The utterances of the live transcript the assistant took a request
    from, each with the part that was the request (`pieces` of the
    request: [{at, text}], it may span several)."""
    if not log:
        return []
    # the part of each piece that was said to sand, by the piece's time
    parts: dict[float, str] = {}
    for r in log.get('requests', []):
        pieces = r.get('pieces')
        if not r.get('taken') or not isinstance(pieces, list):
            continue
        for piece in pieces:
            if not isinstance(piece, dict):
                continue
            at, text = piece.get('at'), piece.get('text')
            if isinstance(at, int | float) and isinstance(text, str) and text.strip():
                parts.setdefault(at, text)
    return [
        Utterance(str(h.get('text', '')), bool(h.get('pending')), parts[h.get('at')])
        for h in log.get('heard', [])
        if h.get('at') in parts
    ]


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
    assistant: str | None = Form(None),
) -> InputCollectionResponse:
    """Add audio to an InputCollection entry, optionally labeled.

    collection_entry_id names the target collection exactly (an upload
    can hold more than one). `transcript` carries the live transcription
    result when the user chose to store it (the GUI toggle, defaulting
    to the store_live_transcript config): the AudioInput is then created
    pre-transcribed and whisper is skipped. Absent -> the live text was
    display-only and whisper transcribes the audio (issue #47).
    `assistant`: the lab view assistant's log of the recording (JSON),
    stored as an event in `sheet_edit/` once the recording is stored (a
    second request: one NOMAD request writes one directory).
    """
    collections = collections_service(request)
    input_service = inputs_service(request)
    token = get_bearer_token(request)

    filename = normalize_audio_filename(file.filename or 'audio.m4a')
    if filename is None:
        raise HTTPException(
            status_code=415,
            detail='Unsupported audio format; use one of: '
            + ', '.join(sorted(AUDIO_EXTENSIONS)),
        )

    audio = await read_upload(file)
    log = None
    if assistant:
        try:
            log = json.loads(assistant)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail='assistant: not JSON') from exc
        if not isinstance(log, dict):
            raise HTTPException(status_code=422, detail='assistant: not an object')

    try:
        async with upload_lock(upload_id), collections.build_client(token) as client:
            await refuse_sent(
                sending_service(request), client, upload_id, collection_entry_id
            )
            live = None
            heard = (transcript or '').strip()
            marked = mark(heard, _taken_utterances(log))
            if not unmarked(mark_stop(heard)):
                heard = ''  # nothing but the stop command: NOMAD transcribes it
            by = (await who_am_i(client))['user_id'] if heard or log is not None else ''
            if heard:
                live = LiveTranscript(
                    text=heard,
                    model=f'deepgram/{request.app.state.deepgram_model}',
                    by=by,
                    marked=marked,
                )
            result = await input_service.add_audio(
                client,
                upload_id,
                AudioUpload(audio=audio, filename=filename, label=label, live=live),
                collection_entry_id=collection_entry_id,
            )
            if log is not None:
                event = assistant_event(
                    log,
                    input_id=result.entry_id,
                    user_id=by,
                    at=datetime.now(timezone.utc),
                )
                store = SheetStore(collections.writer, client, upload_id)
                try:
                    await store.write(events=[event])
                except (NomadAPIError, httpx.HTTPError):
                    # the recording is stored: an error here would make the
                    # browser retry it, and store it twice
                    logger.warning(
                        'assistant log of %s not stored', result.entry_id, exc_info=True
                    )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return InputCollectionResponse(
        **entry_response(collections, result.upload_id, result.entry_id)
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
    collections = collections_service(request)
    input_service = inputs_service(request)
    token = get_bearer_token(request)

    if not body.text.strip():
        raise HTTPException(status_code=400, detail='Note text is empty')

    try:
        async with upload_lock(upload_id), collections.build_client(token) as client:
            await refuse_sent(
                sending_service(request), client, upload_id, collection_entry_id
            )
            result = await input_service.add_written_note(
                client,
                upload_id,
                body.text,
                collection_entry_id=collection_entry_id,
                by=(await who_am_i(client))['user_id'],
                label=body.label.strip(),
            )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return InputCollectionResponse(
        **entry_response(collections, result.upload_id, result.entry_id)
    )


@router.get('/input-collections/{upload_id}/inputs', response_model=InputListResponse)
async def list_inputs(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> InputListResponse:
    """All of the experiment's inputs, in order."""
    collections = collections_service(request)
    input_service = inputs_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            store = SheetStore(collections.writer, client, upload_id)
            inputs = await input_service.collect_inputs(
                client, upload_id, collection_entry_id=collection_entry_id
            )
            status = await store.status()
            confirmed = await stored_confirmations(store)
            ours = status if is_of(status, collection_entry_id) else None
            # first: the block brings the reports up to date, in place
            applied = _applied_inputs(ours, confirmed)
            block = await _sheet_block(
                store,
                collection_entry_id,
                status=status,
                confirmed=confirmed,
                texts={i.entry_id: i.text for i in inputs},
            )
            locked = await stored_checkpoint(store)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return InputListResponse(
        sheet_block=block,
        status_at=ours.get('updated_at') if ours else None,
        inputs=[
            InputItemModel(
                entry_id=item.entry_id,
                entry_url=collections.entry_url(upload_id, item.entry_id),
                kind=item.kind,
                label=item.label,
                datetime=item.datetime,
                text=item.text,
                corrected=item.corrected,
                status=item.status,
                transcribing=item.transcribing,
                applied=item.entry_id in applied,
                locked=item.entry_id in locked,
            )
            for item in inputs
        ],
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
    """Save the user's text of one input. Not an empty one, and not while
    a recording is transcribed: the machine's text would replace it. Only
    entries referenced by the collection are revisable."""
    collections = collections_service(request)
    input_service = inputs_service(request)
    token = get_bearer_token(request)
    text = body.text.strip()
    if not text:
        raise HTTPException(
            status_code=400, detail='an update cannot be empty; delete it instead'
        )

    try:
        async with upload_lock(upload_id), collections.build_client(token) as client:
            await refuse_sent(
                sending_service(request), client, upload_id, collection_entry_id
            )
            store = SheetStore(collections.writer, client, upload_id)
            await _unlocked(store, entry_id)
            item = await _input_of(
                client, input_service, upload_id, collection_entry_id, entry_id
            )
            if item is not None and item.transcribing:
                raise HTTPException(
                    status_code=409,
                    detail='the recording is being transcribed; wait for its text',
                )
            by = (await who_am_i(client))['user_id']
            # first: a revision saved with its old confirmations kept would
            # count as confirmed again if its words were changed back; not
            # for an input the revision is refused on
            if item is not None:
                await _drop_decisions(store, entry_id)
            kind = await input_service.revise_input(
                client,
                upload_id,
                entry_id,
                text,
                collection_entry_id=collection_entry_id,
                by=by,
            )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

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
    collections = collections_service(request)
    input_service = inputs_service(request)
    token = get_bearer_token(request)

    try:
        async with upload_lock(upload_id), collections.build_client(token) as client:
            await refuse_sent(
                sending_service(request), client, upload_id, collection_entry_id
            )
            kind = await input_service.revise_input_label(
                client,
                upload_id,
                entry_id,
                body.label,
                collection_entry_id=collection_entry_id,
            )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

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
    collections = collections_service(request)
    input_service = inputs_service(request)
    token = get_bearer_token(request)

    try:
        async with upload_lock(upload_id), collections.build_client(token) as client:
            await refuse_sent(
                sending_service(request), client, upload_id, collection_entry_id
            )
            store = SheetStore(collections.writer, client, upload_id)
            await _unlocked(store, entry_id)
            item = await _input_of(
                client, input_service, upload_id, collection_entry_id, entry_id
            )
            if item is not None:
                await _drop_decisions(store, entry_id)
            await input_service.delete_input(
                client,
                upload_id,
                entry_id,
                collection_entry_id=collection_entry_id,
            )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return Response(status_code=204)


async def _unlocked(store: SheetStore, entry_id: str) -> None:
    if entry_id in await stored_checkpoint(store, strict=True):
        raise HTTPException(status_code=409, detail=LOCKED)


async def _sheet_block(
    store: SheetStore,
    collection_entry_id: str,
    *,
    status: Status | None,
    confirmed: dict[str, Confirmation] | None,
    texts: dict[str, str | None],
) -> str | None:
    """Why `final_sheet` would refuse, or None. Not that its file is gone
    or was changed by hand: only a download reads it."""
    why = busy(status, collection_entry_id)
    if why is not None or status is None:
        return why or not_ready(None, texts, final_stored=False)
    if status.get('phase') == 'completed':
        rejected = await stored_rejections(store)
        status = with_confirmations(status, confirmed, rejected)
        return not_ready(status, texts, final_stored=True)
    final = await store.final()
    return not_ready(status, texts, final_stored=final is not None)


def _applied_inputs(
    status: Status | None, confirmed: dict[str, Confirmation] | None
) -> set[str]:
    """The inputs (entry ids) named by a confirmation that is still one
    of their edits: an earlier input revised or deleted leaves it
    matching nothing once the job read it again. None without this
    collection's status: the upload's sheet is not its. A damaged file
    is read as none here (a listing); the confirm endpoint refuses on it."""
    if confirmed is None or status is None:
        return set()
    # an input a running job has not reported yet counts by its record
    # a held key is not in the sheet (finding T)
    ready = {
        report['entry_id']: ready_keys(report) - set(report.get('held', []))
        for report in reports(status)
    }
    return {c.input for c in still_matching(confirmed, ready).values()}


async def _input_of(
    client,
    input_service: InputsService,
    upload_id: str,
    collection_entry_id: str,
    entry_id: str,
):
    """The collection's input of this entry id; None when it is not one
    (the revise or delete that follows refuses it)."""
    inputs = await input_service.collect_inputs(
        client, upload_id, collection_entry_id=collection_entry_id
    )
    return next((i for i in inputs if i.entry_id == entry_id), None)


async def _drop_decisions(store: SheetStore, entry_id: str) -> None:
    """Remove the confirmations and rejections of an input that was
    revised or deleted: they were bound to its old words, and words
    changed back must not count as decided again. The next job reads it
    (and every later input, whose sheet before changed) anew. Both files
    are read before either is written: a damaged one changes nothing."""
    confirmed = await stored_confirmations(store, strict=True)
    rejected = await stored_rejections(store, strict=True)
    kept = {key: c for key, c in confirmed.items() if c.input != entry_id}
    if len(kept) < len(confirmed):
        await store.write_confirmations(confirmations_json(kept))
    still = {key: r for key, r in rejected.items() if r['input'] != entry_id}
    if len(still) < len(rejected):
        await store.write_rejections(still)
