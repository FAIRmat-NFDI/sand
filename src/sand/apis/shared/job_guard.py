"""One change at a time: per upload, none while the edit job runs, and
none once the sheet was sent."""

import asyncio

import httpx
from fastapi import HTTPException

from sand.rules.job_status import job_running
from sand.services.sending import SendingService

# Serializes check-then-start per upload within this process, and the
# 'starting' reservation snapshot covers the window until the workflow's
# first own snapshot. A multi-process deployment could still race in the
# instant between two processes' checks - accepted for the lab scale.
_upload_locks: dict[str, asyncio.Lock] = {}


def upload_lock(upload_id: str) -> asyncio.Lock:
    """For every read-then-write of one of the upload's files."""
    lock = _upload_locks.get(upload_id)
    if lock is None:
        lock = _upload_locks[upload_id] = asyncio.Lock()
    return lock


def not_while_running(status: dict | None, then: str) -> None:
    if job_running(status):
        raise HTTPException(
            status_code=409, detail=f'the updates are being read; {then}'
        )


async def refuse_sent(
    sending: SendingService,
    client: httpx.AsyncClient,
    upload_id: str,
    collection_entry_id: str,
) -> None:
    """A sent sheet is done: its batch is in NOMAD. Waited for: a write
    just before may not be readable yet, and the link of a send that
    timed out lands first."""
    sent = await sending.sent_sheet(client, upload_id, collection_entry_id, wait=True)
    if sent is not None:
        raise HTTPException(
            status_code=409,
            detail='this sheet was sent to NOMAD as a batch and cannot '
            'change any more; for a changed batch, start a new sheet from it '
            '(its samples need new Nomad IDs)',
        )
