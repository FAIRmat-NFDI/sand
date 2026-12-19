"""Send the final sheet to NOMAD. The rules are in `sand.rules.sending`."""

import asyncio

from fastapi import APIRouter, HTTPException, Request

from sand.apis.deps import get_bearer_token
from sand.apis.shared.http import (
    collections_service,
    http_error,
    inputs_service,
    sending_service,
)
from sand.apis.shared.job_guard import refuse_sent, upload_lock
from sand.apis.shared.sheet_files import final_sheet
from sand.models.input_collections import SentSheetModel
from sand.rules.sending import is_are, nomad_ids, not_sendable, some_of
from sand.services.input_collections import EntryHandle, InputCollectionsService
from sand.services.nomad_api import NomadAPIError
from sand.sheet_edit import catalog
from sand.sheet_store import SheetStore

router = APIRouter()


@router.get('/input-collections/{upload_id}/sent', response_model=SentSheetModel | None)
async def sent_sheet(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> SentSheetModel | None:
    """Where the sheet was sent to NOMAD; null if not yet."""
    collections = collections_service(request)
    sending = sending_service(request)
    token = get_bearer_token(request)

    try:
        async with collections.build_client(token) as client:
            sent = await sending.sent_sheet(client, upload_id, collection_entry_id)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return _sent_model(collections, sent, sent.name) if sent else None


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
    """Send the final sheet (`final_sheet`) to a new upload as
    '<batch>.xlsx', named as NOMAD's parser names the batch, so the parser
    reads it into entries there. The sheet's own upload keeps the
    recordings, notes and changelog. Once only (`refuse_sent`). Refused while a sample's Nomad
    ID is another's, in the sheet or in NOMAD: NOMAD's parsers find
    samples by it."""
    collections = collections_service(request)
    input_service = inputs_service(request)
    sending = sending_service(request)
    token = get_bearer_token(request)

    try:
        async with upload_lock(upload_id), collections.build_client(token) as client:
            store = SheetStore(collections.writer, client, upload_id)
            await refuse_sent(sending, client, upload_id, collection_entry_id)
            sheet = await final_sheet(
                client, store, input_service, upload_id, collection_entry_id
            )
            built = await asyncio.to_thread(catalog.build, sheet)
            why = not_sendable(built)
            if why is not None:
                raise HTTPException(status_code=422, detail=why)
            # first: the samples of an upload a failed send left would
            # count as in NOMAD already
            await sending.take_back_left(client, upload_id, collection_entry_id)
            used = await sending.lab_ids_in_use(client, nomad_ids(built))
            if used:
                raise HTTPException(
                    status_code=409,
                    detail=f"{len(used)} of the sheet's Nomad IDs {is_are(used)} "
                    f'in NOMAD already ({some_of(used)}): change the date or '
                    'the batch name, so the samples get new IDs',
                )
            batch = catalog.batch_id(built)
            sent = await sending.send_sheet(
                client, upload_id, collection_entry_id, f'{batch}.xlsx', sheet
            )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return _sent_model(collections, sent, batch)


def _sent_model(
    collections: InputCollectionsService, sent: EntryHandle, name: str = ''
) -> SentSheetModel:
    return SentSheetModel(
        upload_id=sent.upload_id,
        entry_id=sent.entry_id,
        upload_url=collections.upload_url(sent.upload_id),
        name=name,
    )
