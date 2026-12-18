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
from sand.apis.shared.job_guard import upload_lock
from sand.apis.shared.sheet_files import final_sheet
from sand.models.input_collections import SentSheetModel
from sand.rules.sending import is_are, nomad_ids, not_same_batch, not_sendable, some_of
from sand.services.input_collections import EntryHandle, InputCollectionsService
from sand.services.nomad_api import NomadAPIError
from sand.sheet_edit import catalog
from sand.sheet_edit.workbook import sha256
from sand.sheet_store import NotStored, SheetStore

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

    return _sent_model(collections, sent) if sent else None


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
    recordings, notes and changelog. Refused while a sample's Nomad ID is
    another's, in the sheet or in NOMAD: NOMAD's parsers find samples by
    it. Sent again, it replaces the sheet there (`_sent_before`)."""
    collections = collections_service(request)
    input_service = inputs_service(request)
    sending = sending_service(request)
    token = get_bearer_token(request)

    try:
        async with upload_lock(upload_id), collections.build_client(token) as client:
            store = SheetStore(collections.writer, client, upload_id)
            # waited for: the link of a send that timed out lands first
            sent = await sending.sent_sheet(
                client, upload_id, collection_entry_id, wait=True
            )
            sheet = await final_sheet(
                client, store, input_service, upload_id, collection_entry_id
            )
            built = await asyncio.to_thread(catalog.build, sheet)
            why = not_sendable(built)
            if why is not None:
                raise HTTPException(status_code=422, detail=why)
            lab_ids = nomad_ids(built)
            published = (
                await sending.upload_published(client, sent.upload_id) if sent else None
            )
            records = await store.sent() or {}
            if published is None:
                # never sent, or its upload deleted in NOMAD: a new one
                sent = None
                file_name, before, new_ids = (
                    f'{catalog.batch_id(built)}.xlsx',
                    None,
                    lab_ids,
                )
                # first: its samples would count as in NOMAD already
                await sending.take_back_left(client, upload_id, collection_entry_id)
            else:
                if published:
                    raise HTTPException(
                        status_code=409,
                        detail='the batch in NOMAD is published and cannot '
                        f'change: {collections.upload_url(sent.upload_id)}',
                    )
                file_name, before = await _sent_before(
                    client, collections, records.get(collection_entry_id), sent
                )
                old = await asyncio.to_thread(catalog.build, before)
                why = not_same_batch(before, old, sheet, built)
                if why is not None:
                    raise HTTPException(status_code=409, detail=why)
                old_ids = {s.nomad_id for s in old.samples}
                new_ids = [i for i in lab_ids if i not in old_ids]
            used = await sending.lab_ids_in_use(client, new_ids)
            if used:
                raise HTTPException(
                    status_code=409,
                    detail=f"{len(used)} of the sheet's Nomad IDs {is_are(used)} "
                    f'in NOMAD already ({some_of(used)}): '
                    + (
                        'change the date or the batch name, so the samples get new IDs'
                        if sent is None
                        # the samples sent before must keep theirs (`not_same_batch`)
                        else 'give the added samples other IDs'
                    ),
                )
            # recorded before the sheet goes: whatever lands in NOMAD is known
            records[collection_entry_id] = {
                'file_name': file_name,
                'before': sha256(before) if before else None,
                'sent': sha256(sheet),
            }
            try:
                await store.write(sent=records, check=True)
            except NotStored as why:
                raise HTTPException(
                    status_code=502, detail=f'{why}; try again'
                ) from why
            if sent is None:
                sent = await sending.send_sheet(
                    client, upload_id, collection_entry_id, file_name, sheet
                )
            else:
                # NOMAD has no conditional write: looked at once more, right
                # before, so a change there is lost only within this request
                there = await collections.writer.read_raw_file(
                    client, sent.upload_id, file_name
                )
                if there != before:
                    raise HTTPException(
                        status_code=409,
                        detail='the sheet in NOMAD was changed there just now, '
                        f'so it stays as it is: {collections.upload_url(sent.upload_id)}',
                    )
                await sending.resend_sheet(client, sent, file_name, sheet)
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return _sent_model(collections, sent)


async def _sent_before(
    client, collections: InputCollectionsService, record: dict | None, sent: EntryHandle
) -> tuple[str, bytes]:
    """The sent sheet's file name and the sheet NOMAD holds, when sand may
    overwrite it: the one sand sent last, or the one before it when that
    send failed (`record`, the collection's in `SheetStore.sent`). Not one
    changed in NOMAD since, nor an older one put back there: the samples
    added after it have entries."""
    url = collections.upload_url(sent.upload_id)
    if not isinstance(record, dict) or not record.get('file_name'):
        raise HTTPException(
            status_code=409,
            detail='what was sent is not recorded here, so the sheet in NOMAD '
            f'stays as it is: {url}',
        )
    # waited for: a send or an edit there still on its way lands first
    there = await collections.writer.read_raw_file(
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


def _sent_model(
    collections: InputCollectionsService, sent: EntryHandle
) -> SentSheetModel:
    return SentSheetModel(
        upload_id=sent.upload_id,
        entry_id=sent.entry_id,
        upload_url=collections.upload_url(sent.upload_id),
    )
