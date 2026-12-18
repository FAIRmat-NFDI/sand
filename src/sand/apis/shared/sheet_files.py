"""The sheet's files (`sand.sheet_store`) as the endpoints use them: a
file that cannot be used is refused with an HTTPException."""

from fastapi import HTTPException

from sand.rules.decisions import with_confirmations
from sand.rules.final_sheet import busy, not_ready
from sand.rules.job_status import Status, is_of, stopped_as_failed
from sand.services.inputs import InputsService
from sand.sheet_edit.session import (
    Confirmation,
    load_confirmations,
)
from sand.sheet_edit.workbook import sha256
from sand.sheet_store import SheetStore

LOCKED = 'confirmed with Confirm all; Reset all to change it'


async def stored_status(store: SheetStore, collection_entry_id: str) -> Status:
    """The collection's status with the decisions made since the job ran."""
    status = await store.status()
    if not is_of(status, collection_entry_id):
        raise HTTPException(status_code=404, detail='no edit job for this sheet yet')
    status = stopped_as_failed(status)
    confirmed = await stored_confirmations(store)
    rejected = await stored_rejections(store)
    return with_confirmations(status, confirmed, rejected)


# The decision files. A damaged one is never overwritten: what changes
# them refuses on it (strict), what only shows them reads it as none.


async def _decision_file(read, *, what: str, strict: bool):
    try:
        return await read()
    except ValueError as why:
        if not strict:
            return None
        raise HTTPException(
            status_code=409, detail=f'{what} file damaged: {why}'
        ) from why


async def stored_confirmations(
    store: SheetStore, *, strict: bool = False
) -> dict[str, Confirmation] | None:
    async def read():
        return load_confirmations(await store.confirmations())

    return await _decision_file(read, what='confirmations', strict=strict)


async def stored_rejections(store: SheetStore, *, strict: bool = False) -> dict | None:
    return await _decision_file(store.rejections, what='rejections', strict=strict)


async def stored_checkpoint(store: SheetStore, *, strict: bool = False) -> set[str]:
    """The inputs behind the last Confirm all."""
    locked = await _decision_file(store.checkpoint, what='checkpoint', strict=strict)
    return locked or set()


async def final_sheet(
    client,
    store: SheetStore,
    input_service: InputsService,
    upload_id: str,
    collection_entry_id: str,
) -> bytes:
    """The sheet the last completed job left (the original plus the
    confirmed edits), once every edit is decided; or the uploaded one
    while there is nothing to read into it. HTTPException otherwise, for
    the reasons of `sand.rules.final_sheet`."""
    status = await store.status()
    why = busy(status, collection_entry_id)
    if why is not None:
        raise HTTPException(status_code=409, detail=why)
    final = await store.final() if status is not None else None
    completed = status is not None and status.get('phase') == 'completed'
    if completed:
        if final is None:
            raise HTTPException(status_code=404, detail='no final sheet stored')
        if sha256(final) != status.get('final'):
            # a file touched by hand
            raise HTTPException(
                status_code=409,
                detail='the stored sheet is not the one the last job '
                'recorded; run the job again',
            )
        confirmed = await stored_confirmations(store)
        rejected = await stored_rejections(store)
        status = with_confirmations(status, confirmed, rejected)
    inputs = await input_service.collect_inputs(
        client, upload_id, collection_entry_id=collection_entry_id
    )
    texts = {i.entry_id: i.text for i in inputs}
    why = not_ready(status, texts, final_stored=final is not None)
    if why is not None:
        raise HTTPException(status_code=409, detail=why)
    if completed:
        return final
    sheet = await store.original()
    if sheet is None:
        raise HTTPException(status_code=404, detail='no sheet was uploaded here')
    return sheet
