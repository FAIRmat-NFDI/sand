"""The sheets: list, rename, new from a batch in NOMAD."""

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import PurePath

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from sand.apis.deps import get_bearer_token
from sand.apis.shared.http import (
    collections_service,
    entry_response,
    http_error,
    nomad_detail,
    sending_service,
    sent_model,
)
from sand.models.input_collections import (
    BatchCheckModel,
    BatchListResponse,
    BatchModel,
    DifferenceModel,
    FromBatchRequest,
    InputCollectionListResponse,
    InputCollectionSummaryModel,
    OriginModel,
    RenameRequest,
    StartFieldModel,
    StartFieldsModel,
)
from sand.services.batch_check import differences, expected_files, nomad_files
from sand.services.input_collections import EntryHandle, InputCollectionsService
from sand.services.nomad_api import NomadAPIError, entry_mainfile, upload_name
from sand.sheet_edit import catalog, start, view
from sand.sheet_edit.workbook import ingest_problems
from sand.sheet_store import SheetStore

router = APIRouter()

logger = logging.getLogger(__name__)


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
                project=b.project,
            )
            for b in batches
        ]
    )


@router.get('/input-collections', response_model=InputCollectionListResponse)
async def list_input_collections(request: Request) -> InputCollectionListResponse:
    """The user's unpublished sheets (InputCollection entries), each with
    where it was sent, if it was."""
    collections = collections_service(request)
    sending = sending_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            input_collections = await collections.list_input_collections(client)
            try:
                sent = await sending.sent_sheets(client)
            except (NomadAPIError, httpx.HTTPError):
                # the list still opens: a sent sheet is found sent when
                # opened (GET .../sent)
                logger.exception('could not read which sheets were sent')
                sent = {}
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return InputCollectionListResponse(
        input_collections=[
            InputCollectionSummaryModel(
                name=e.name,
                created=e.created,
                sent=sent_model(collections, sent.get(e.entry_id)),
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
        raise HTTPException(status_code=400, detail='Give the draft a name')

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
    '/input-collections/from-batch',
    response_model=InputCollectionSummaryModel,
    status_code=201,
)
async def create_sheet_from_batch(
    body: FromBatchRequest, request: Request
) -> InputCollectionSummaryModel:
    """A new sheet whose original is a copy of a batch sheet in NOMAD
    (`list_batches`), published or not; the batch stays as it is. A sheet
    sand can't read is refused, with its problems."""
    collections = collections_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            mainfile, xlsx = await _batch_sheet(
                client, collections, body.upload_id, body.entry_id
            )
            problems = await asyncio.to_thread(ingest_problems, xlsx)
            if problems:
                raise HTTPException(status_code=422, detail={'problems': problems})
            try:
                xlsx, started = await asyncio.to_thread(
                    start.with_start_fields, xlsx, body.fields
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            file_name = PurePath(mainfile).name
            batch = PurePath(file_name).stem
            name = body.name.strip() or f'{batch} (draft)'
            origin = {
                'upload_id': body.upload_id,
                'entry_id': body.entry_id,
                'name': batch,
            }
            if body.check is not None:
                origin['check'] = body.check.model_dump()
            if started:
                origin['started_with'] = started  # {header: [batch's, draft's]}
            result = await _new_sheet(
                client, collections, name, file_name, xlsx, copied_from=origin
            )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return _new_sheet_model(collections, name, result)


@router.get('/batches/{upload_id}/{entry_id}/view')
async def batch_view(upload_id: str, entry_id: str, request: Request) -> dict:
    """A batch's Excel as a draft's sheet view (`view.sheet_view`): the
    page tells the batches apart by it (project, layer stack, what
    varies). 422 for an Excel sand can't read."""
    collections = collections_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            _, xlsx = await _batch_sheet(client, collections, upload_id, entry_id)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    problems, built = await asyncio.to_thread(_view_of, xlsx)
    if problems:
        raise HTTPException(status_code=422, detail={'problems': problems})
    return built


@router.get(
    '/batches/{upload_id}/{entry_id}/start-fields', response_model=StartFieldsModel
)
async def batch_start_fields(
    upload_id: str, entry_id: str, request: Request
) -> StartFieldsModel:
    """The batch's Date, Project_Name, Batch and Subbatch, which a new
    draft can start with other values (`sheet_edit.start`)."""
    collections = collections_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            _, xlsx = await _batch_sheet(client, collections, upload_id, entry_id)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    problems = await asyncio.to_thread(ingest_problems, xlsx)
    if problems:
        raise HTTPException(status_code=422, detail={'problems': problems})
    fields = await asyncio.to_thread(start.start_fields, xlsx)
    return StartFieldsModel(
        fields=[
            StartFieldModel(
                header=f.header,
                values=f.values,
                editable=f.editable,
                why_kept=f.why_kept,
            )
            for f in fields
        ]
    )


def _view_of(xlsx: bytes) -> tuple[list[str], dict | None]:
    problems = ingest_problems(xlsx)
    if problems:
        return problems, None
    return [], view.sheet_view(catalog.build(xlsx), None)


@router.get('/batches/{upload_id}/{entry_id}/check', response_model=BatchCheckModel)
async def check_batch(
    upload_id: str, entry_id: str, request: Request
) -> BatchCheckModel:
    """Does NOMAD still hold what the lab's parser makes of this batch
    sheet (`batch_check`)? Asked before a copy; it never stops one, so a
    sheet the parser can't read is "not checked", not an error."""
    collections = collections_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            _, xlsx = await _batch_sheet(client, collections, upload_id, entry_id)
            actual = await nomad_files(client, upload_id)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    try:
        expected = await asyncio.to_thread(expected_files, xlsx, upload_id)
    except ImportError:
        return BatchCheckModel(
            checked=False, reason="the lab's parser is not installed in this NOMAD"
        )
    except Exception:
        logger.exception('the batch parser failed on %s in %s', entry_id, upload_id)
        return BatchCheckModel(
            checked=False, reason="the lab's parser could not read this Excel"
        )

    return BatchCheckModel(
        checked=True,
        differences=[DifferenceModel(**vars(d)) for d in differences(expected, actual)],
    )


async def _batch_sheet(
    client, collections: InputCollectionsService, upload_id: str, entry_id: str
) -> tuple[str, bytes]:
    """The batch's Excel: its path in the upload, and its bytes."""
    # any entry the user can see: a colleague's published batch too
    mainfile = await entry_mainfile(client, upload_id, entry_id, step='batch_sheet')
    # a published upload is read-only: wait=False reads it as it is
    xlsx = await collections.writer.read_raw_file(
        client, upload_id, mainfile, wait=False
    )
    if xlsx is None:
        raise HTTPException(
            status_code=404, detail=f'{mainfile} is not in its upload any more'
        )
    return mainfile, xlsx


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
                detail=f'{nomad_detail(exc)}; the half-made draft '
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
    """The batch sheet in NOMAD this sheet was copied from, None if not
    known."""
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
    try:
        check = BatchCheckModel.model_validate(origin['check'])
    except (KeyError, ValidationError):
        # copied before the check, or a damaged record of it
        check = None
    # read now: the project may be renamed in NOMAD since the copy. Only
    # a hint, the origin is shown without it
    try:
        async with collections.build_client(token) as client:
            project = await upload_name(client, origin['upload_id'])
    except (NomadAPIError, httpx.HTTPError):
        project = None
    return OriginModel(
        upload_id=origin['upload_id'],
        entry_id=origin['entry_id'],
        name=origin['name'],
        upload_url=collections.upload_url(origin['upload_id']),
        project=project or '',
        check=check,
    )
