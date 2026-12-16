"""One change at a time: per upload, and none while the edit job runs."""

import asyncio

from fastapi import HTTPException

from sand.rules.job_status import job_running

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
