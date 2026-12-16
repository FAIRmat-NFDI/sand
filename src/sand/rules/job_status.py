"""The edit job's status file: does a job run? No HTTP and no NOMAD here."""

from datetime import datetime, timezone

# A crashed worker can leave a non-terminal status behind; after this long
# without an update the guard stops trusting it and allows a fresh start.
STALE_JOB_S = 30 * 60


def job_running(status: dict | None) -> bool:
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


def stopped_as_failed(status: dict) -> dict:
    """A job that stopped answering (a crashed worker, a reservation whose
    start never reached Temporal) as the failure it is: the page would
    wait on it forever. Any other status unchanged."""
    if status.get('phase') in ('completed', 'failed') or job_running(status):
        return status
    return {
        **{k: v for k, v in status.items() if k != 'asking'},
        'phase': 'failed',
        'stale': True,
        'error': 'the job stopped: no progress for '
        f'{STALE_JOB_S // 60} minutes; read the updates again',
    }


def reservation(collection_entry_id: str, phase: str, **fields) -> dict:
    """A status written by the API: visible to any check until the
    workflow's first own snapshot replaces it."""
    return {
        'job_id': 'starting',
        'phase': phase,
        'collection_entry_id': collection_entry_id,
        'updated_at': datetime.now(timezone.utc).isoformat(),
        **fields,
    }
