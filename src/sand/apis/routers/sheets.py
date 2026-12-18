"""The sheets: list, rename, new from a file or from a batch in NOMAD."""

import asyncio
from datetime import datetime, timezone
from pathlib import PurePath

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile

from sand.apis.deps import get_bearer_token
from sand.apis.shared.http import (
    collections_service,
    entry_response,
    http_error,
    nomad_detail,
    read_upload,
    sending_service,
)
from sand.models.input_collections import (
    BatchListResponse,
    BatchModel,
    FromBatchRequest,
    InputCollectionListResponse,
    InputCollectionSummaryModel,
    OriginModel,
    RenameRequest,
)
from sand.services.input_collections import EntryHandle, InputCollectionsService
from sand.services.nomad_api import NomadAPIError, entry_mainfile
from sand.sheet_edit.workbook import ingest_problems
from sand.sheet_store import SheetStore

router = APIRouter()


@router.get('/batches', response_model=BatchListResponse)
async def list_batches(request: Request) -> BatchListResponse:
    """The user's batch sheets in NOMAD (`SendingService.list_batches`)."""
    collections = collections_service(request)
    sending = sending_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            batches = await sending.list_batches(client)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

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
                upload_url=collections.upload_url(b.upload_id),
            )
            for b in batches
        ]
    )


@router.get('/input-collections', response_model=InputCollectionListResponse)
async def list_input_collections(request: Request) -> InputCollectionListResponse:
    """The user's unpublished experiments (InputCollection entries)."""
    collections = collections_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            input_collections = await collections.list_input_collections(client)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return InputCollectionListResponse(
        input_collections=[
            InputCollectionSummaryModel(
                name=e.name,
                created=e.created,
                **entry_response(collections, e.upload_id, e.entry_id),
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
    collections = collections_service(request)
    token = get_bearer_token(request)

    name = ' '.join(body.name.split())
    if not name:
        raise HTTPException(status_code=400, detail='Give the sheet a name')

    try:
        async with collections.build_client(token) as client:
            renamed = await collections.rename_input_collection(
                client, upload_id, collection_entry_id, name
            )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return InputCollectionSummaryModel(
        name=renamed.name,
        created=renamed.created,
        **entry_response(collections, upload_id, collection_entry_id),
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
    collections = collections_service(request)
    token = get_bearer_token(request)

    xlsx = await read_upload(file)
    # openpyxl work in a thread: a large sheet must not stall the API
    problems = await asyncio.to_thread(ingest_problems, xlsx)
    if problems:
        raise HTTPException(status_code=422, detail={'problems': problems})
    file_name = PurePath(file.filename or '').name
    name = name.strip() or PurePath(file_name).stem or 'sheet'

    try:
        async with collections.build_client(token) as client:
            result = await _new_sheet(client, collections, name, file_name, xlsx)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return _new_sheet_model(collections, name, result)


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
    collections = collections_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            # any entry the user can see: a colleague's published batch too
            mainfile = await entry_mainfile(
                client, body.upload_id, body.entry_id, step='batch_sheet'
            )
            # a published upload is read-only: wait=False reads it as it is
            xlsx = await collections.writer.read_raw_file(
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
                client, collections, name, file_name, xlsx, copied_from=origin
            )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return _new_sheet_model(collections, name, result)


async def _new_sheet(  # noqa: PLR0913
    client,
    collections: InputCollectionsService,
    name: str,
    file_name: str,
    xlsx: bytes,
    *,
    copied_from: dict | None = None,
) -> EntryHandle:
    """A collection with its original sheet, unchanged, and where that was
    copied from, in one write; all of it or nothing."""
    # the file's name is the original's download name later
    result = await collections.create_input_collection(
        client, name, description=file_name
    )
    try:
        store = SheetStore(collections.writer, client, result.upload_id)
        await store.write(original=xlsx, copied_from=copied_from)
    except NomadAPIError as exc:
        # without its sheet the collection's edit job can only fail: take
        # it back
        try:
            await collections.delete_input_collection(client, result.upload_id)
        except NomadAPIError:
            raise HTTPException(
                status_code=502,
                detail=f'{nomad_detail(exc)}; the half-made sheet '
                f'{result.upload_id} could not be removed either',
            ) from exc
        raise
    return result


def _new_sheet_model(
    collections: InputCollectionsService, name: str, result: EntryHandle
) -> InputCollectionSummaryModel:
    return InputCollectionSummaryModel(
        name=name,
        # NOMAD stamps the entry a moment later; the list shows this one
        created=datetime.now(timezone.utc).isoformat(),
        **entry_response(collections, result.upload_id, result.entry_id),
    )


@router.get('/input-collections/{upload_id}/origin', response_model=OriginModel | None)
async def sheet_origin(upload_id: str, request: Request) -> OriginModel | None:
    """The batch sheet in NOMAD this sheet was copied from, None if it was
    uploaded from a file."""
    collections = collections_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            store = SheetStore(collections.writer, client, upload_id)
            origin = await store.copied_from(wait=False)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    keys = ('upload_id', 'entry_id', 'name')
    if origin is None or not all(isinstance(origin.get(k), str) for k in keys):
        return None
    return OriginModel(
        upload_id=origin['upload_id'],
        entry_id=origin['entry_id'],
        name=origin['name'],
        upload_url=collections.upload_url(origin['upload_id']),
    )
