"""The sheet's files in its upload (`sheet_edit.session`), as the
endpoints read and write them. A file that cannot be used is refused
with an HTTPException."""

import json

from fastapi import HTTPException

from sand.apis.shared.job_guard import not_while_running
from sand.rules.decisions import not_final, with_confirmations
from sand.rules.job_status import stopped_as_failed
from sand.services.voice_eln import VoiceElnService
from sand.sheet_edit.session import (
    CHECKPOINT_FILE,
    CONFIRMATIONS_FILE,
    FINAL_FILE,
    ORIGINAL_FILE,
    REJECTIONS_FILE,
    STATUS_FILE,
    Confirmation,
    load_confirmations,
    read_checkpoint,
    read_confirmations,
    read_rejections,
)
from sand.sheet_edit.workbook import sha256

JSON_TYPE = 'application/json'
LOCKED = 'confirmed with Confirm all; Reset all to change it'


def json_bytes(payload: dict) -> bytes:
    # as write_json writes it
    return json.dumps(payload, ensure_ascii=False).encode()


async def write_checked(
    client, voice: VoiceElnService, upload_id: str, files: list[tuple[str, dict]]
) -> None:
    """Files of sheet_edit/ in one request, read back: NOMAD's PUT only
    queues the update (the reads wait until it is done)."""
    await voice.writer.upload_raw_files(
        client,
        upload_id,
        [
            (name.rpartition('/')[2], json_bytes(payload), JSON_TYPE)
            for name, payload in files
        ],
        directory=CONFIRMATIONS_FILE.rpartition('/')[0],
    )
    for name, payload in files:
        if await voice.writer.read_json(client, upload_id, name) != json.loads(
            json_bytes(payload)
        ):
            raise HTTPException(
                status_code=502, detail=f'NOMAD did not store {name}; try again'
            )


async def stored_status(
    client, voice: VoiceElnService, upload_id: str, collection_entry_id: str
) -> dict:
    status = await voice.writer.read_json(client, upload_id, STATUS_FILE)
    # the status file is upload-level and an upload can hold several
    # collections: only report a status belonging to the requested one
    if status is None or status.get('collection_entry_id') != collection_entry_id:
        raise HTTPException(status_code=404, detail='no edit job for this sheet yet')
    status = stopped_as_failed(status)
    confirmed = await stored_confirmations(client, voice, upload_id)
    rejected = await stored_rejections(client, voice, upload_id)
    return with_confirmations(status, confirmed, rejected)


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


async def stored_confirmations(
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


async def stored_rejections(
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


async def stored_checkpoint(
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


async def final_sheet(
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
    not_while_running(status, 'wait for it')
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
        confirmed = await stored_confirmations(client, voice, upload_id)
        rejected = await stored_rejections(client, voice, upload_id)
        inputs = await voice.collect_inputs(
            client, upload_id, collection_entry_id=collection_entry_id
        )
        why = not_final(
            with_confirmations(status, confirmed, rejected),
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
