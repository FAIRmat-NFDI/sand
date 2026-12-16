"""The edit job's status: the one place that says what is in it, builds
it and asks it questions. The API reserves it, the job writes it, the
page polls it (`session.STATUS_FILE`). No HTTP and no NOMAD here, and no
clock where the workflow calls: Temporal replays it, so `now` is passed.

The page reads the same names: a field renamed here is renamed in
apis/static/*.js too."""

from datetime import datetime, timezone
from typing import Literal, TypedDict

# A crashed worker can leave a non-terminal status behind; after this long
# without an update the guard stops trusting it and allows a fresh start.
STALE_JOB_S = 30 * 60

# the job id of a status the API wrote: no job has reported yet
RESERVED = 'starting'

Phase = Literal['starting', 'interpreting', 'writing-sheet', 'completed', 'failed']
ENDED = ('completed', 'failed')


# --- what is in it ------------------------------------------------------------


class ReadyEdit(TypedDict):
    """One edit to confirm or reject, as the page shows it."""

    key: str
    line: str
    step: str
    column: str
    old: str
    new: str
    samples: str
    unchanged: str  # the samples left out: they hold the value already
    checks: list[str]


class Report(TypedDict):
    """One input as the job read it, with the decisions it knew."""

    input: int  # 1-based position
    entry_id: str
    text: str
    from_cache: bool
    preview: str
    ready: list[ReadyEdit]
    # keys of `ready`
    confirmed: list[str]  # written
    held: list[str]  # confirmed, waiting for the inputs above (apply.py)
    rejected: list[str]
    # how many parts of the input
    unresolved: int  # disputed, ambiguous or not found
    not_applied: int  # refused by a check
    unchanged: int  # in the sheet already
    cells_written: int
    refused: str | None  # why its confirmed edits were not written


class ShownReport(Report):
    """With the decisions made since the job ran, never stored: added for
    the page by `decisions.with_confirmations`, which also brings
    `confirmed`, `held` and `rejected` up to date (`confirmed` then names
    the held ones too)."""

    confirmed_since: list[str]
    unconfirmed_since: list[str]
    rejected_since: list[str]
    unrejected_since: list[str]
    decide_again: int


class WrittenRow(TypedDict):
    """What written cells hold now (`changelog.written_now`)."""

    step: str
    column: str
    old: str
    value: str
    samples: str


class _Always(TypedDict):
    job_id: str
    collection_entry_id: str  # an upload can hold several collections
    updated_at: str
    inputs: list[Report]  # the inputs read so far, in order


class JobFields(_Always, total=False):
    """What the job says in every phase (a reservation has none of these)."""

    started_at: str  # tells its own reservation from a newer job's
    prompt_version: str
    temperature: float
    model: str


class Result(TypedDict, total=False):
    """Of a completed job, all of it."""

    final: str  # the stored sheet's sha256
    changed: bool
    changes: int
    stale_confirmations: int  # those that match no edit any more
    written: list[WrittenRow]


class _Phase(TypedDict):
    phase: Phase


class Status(JobFields, Result, _Phase, total=False):
    # interpreting
    inputs_total: int
    inputs_replayed: int  # answered before: the model was not asked
    inputs_done: int
    asking: str  # entry id of the input the model reads now
    # failed
    error: str
    stale: bool  # it stopped answering (`stopped_as_failed`); never stored


# --- build it -----------------------------------------------------------------


def starting(collection_entry_id: str, last: list[Report], now: datetime) -> Status:
    """The API's reservation: the guard until the job's first own status.
    `last`: the last run's reports, shown until then."""
    return {
        'job_id': RESERVED,
        'phase': 'starting',
        'collection_entry_id': collection_entry_id,
        'updated_at': now.isoformat(),
        'inputs': last,
    }


def interpreting(
    job: JobFields, *, total: int, replayed: int, done: int, asking: str | None = None
) -> Status:
    status: Status = {
        **job,
        'phase': 'interpreting',
        'inputs_total': total,
        'inputs_replayed': replayed,
        'inputs_done': done,
    }
    if asking is not None:
        status['asking'] = asking
    return status


def with_report(status: Status, report: Report, now: datetime) -> Status:
    return {
        **status,
        'inputs': [*status['inputs'], report],
        'updated_at': now.isoformat(),
    }


def writing_sheet(job: JobFields) -> Status:
    return {**job, 'phase': 'writing-sheet'}


def completed(job: JobFields, result: Result, now: datetime) -> Status:
    return {**job, 'phase': 'completed', 'updated_at': now.isoformat(), **result}


def failed(job: JobFields | Status, error: str) -> Status:
    return {**job, 'phase': 'failed', 'error': error}


# --- ask it -------------------------------------------------------------------


def reports(status: dict | None) -> list[Report]:
    """Its reports, in input order; what is not one is left out."""
    inputs = (status or {}).get('inputs') or []
    return [report for report in inputs if isinstance(report, dict)]


def is_of(status: dict | None, collection_entry_id: str) -> bool:
    """Whether it is this collection's: the file is the upload's, and an
    upload can hold several."""
    return (
        status is not None and status.get('collection_entry_id') == collection_entry_id
    )


def still_ours(current: dict | None, ours: JobFields | Status) -> bool:
    """Whether the stored status (`current`) is still this job's to
    replace: its own, or the reservation made before it started. A newer
    job's reservation is newer than this job's start."""
    if not current:
        return True
    if current.get('job_id') == ours.get('job_id'):
        return True
    if current.get('job_id') != RESERVED:
        return False
    reserved = datetime.fromisoformat(current['updated_at'])
    return reserved <= datetime.fromisoformat(ours['started_at'])


def job_running(status: dict | None) -> bool:
    """NOMAD picks the workflow id, so a duplicate cannot be rejected
    there: the status file is the guard. Any collection's job counts: the
    edit job's files are the upload's, not a collection's."""
    if not status:
        return False
    if status.get('phase') in ENDED:
        return False
    updated = status.get('updated_at')
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(updated)
    except (TypeError, ValueError):
        return False
    return age.total_seconds() < STALE_JOB_S


def stopped_as_failed(status: Status) -> Status:
    """A job that stopped answering (a crashed worker, a reservation whose
    start never reached Temporal) as the failure it is: the page would
    wait on it forever. Any other status unchanged."""
    if status.get('phase') in ENDED or job_running(status):
        return status
    stopped = failed(
        status,
        f'the job stopped: no progress for {STALE_JOB_S // 60} minutes; '
        'read the updates again',
    )
    stopped.pop('asking', None)
    stopped['stale'] = True
    return stopped
