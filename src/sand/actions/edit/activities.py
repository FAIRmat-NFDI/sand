"""The edit job's activities: every one reads what it needs from the
upload and leaves nothing in memory, so Temporal can retry or replay any
of them. The sheet is never patched: each activity rebuilds the state
from the original and the cached proposals (see apply.py)."""

from dataclasses import dataclass
from datetime import datetime, timezone

from temporalio import activity
from temporalio.exceptions import ApplicationError

from sand.actions import common
from sand.actions.edit.models import (
    ApplyInput,
    EditInput,
    JobInput,
    PrepareInput,
    ReplayInput,
    StoreInput,
    WriteStatusInput,
)
from sand.rules.job_status import (
    JobFields,
    Report,
    Result,
    completed,
    reports,
    still_ours,
    with_report,
)
from sand.sheet_edit.apply import (
    Step,
    apply_all,
    lookup,
    next_seq,
    saved_answer,
)
from sand.sheet_edit.catalog import Catalog
from sand.sheet_edit.changelog import Confirmation
from sand.sheet_edit.edits import ProposedEdits
from sand.sheet_edit.session import (
    LlmCache,
    cache_key,
    llm_cache_json,
    load_confirmations,
    load_llm_cache,
)
from sand.sheet_edit.workbook import sha256
from sand.sheet_store import NotStored, SheetStore


def cache_version() -> str:
    """What a cached answer depends on: the reader's prompt and the
    mapping of its proposals to edits."""
    from sand.services.assistant_reader import PROMPT_VERSION
    from sand.sheet_edit.propose import PROPOSE_VERSION

    return f'{PROMPT_VERSION}+{PROPOSE_VERSION}'


@activity.defn
async def collect_edit_inputs(data: EditInput) -> dict:
    """The collection's inputs in order, the confirmations so far and the
    model to ask. Input problems are the user's to fix: non-retryable."""
    reader = common.assistant_reader()
    if not reader.available:
        raise ApplicationError(
            'sand has no model: set assistant_llm_url and assistant_llm_model',
            non_retryable=True,
        )
    collections = common.collections_service()
    input_service = common.inputs_service()
    async with collections.build_client(common.user_token(data.user_id)) as client:
        inputs = await input_service.collect_inputs(
            client, data.upload_id, collection_entry_id=data.collection_entry_id
        )
        store = SheetStore(collections.writer, client, data.upload_id)
        if await store.original() is None:
            raise ApplicationError(
                'no sheet was uploaded for editing in this collection',
                non_retryable=True,
            )
        await _drop_leftover_caches(data)
        pending = [i for i in inputs if i.text is None]
        if pending:
            raise ApplicationError(
                f'{len(pending)} input(s) not transcribed or processed yet; '
                'try again in a moment',
                non_retryable=True,
            )
        try:
            confirmed = await store.confirmations()
            load_confirmations(confirmed)  # malformed entries stop the job here
            # a rejected edit is left out of the sheet the later inputs read
            rejected = sorted(await store.rejections())
        except ValueError as why:
            raise ApplicationError(str(why), non_retryable=True) from why
    return {
        'texts': [i.text for i in inputs],
        'input_entry_ids': [i.entry_id for i in inputs],
        'labels': [i.label for i in inputs],
        'confirmations': confirmed,
        'rejections': rejected,
        'llm_model_name': reader.model,
    }


@activity.defn
async def replay_cached_inputs(data: ReplayInput) -> dict:
    """The leading inputs the model already answered on their sheet,
    applied in one go (files read once): how many there were and the
    reports of those after `data.after`. The first input without a cached
    answer stops it; the workflow reads that one and replays again."""
    files = await _read_files(data)
    steps = apply_all(
        files.original,
        data.texts,
        _never_asked,
        set(files.confirmations),
        files.cache.answers,
        cached_only=True,
        rejected=frozenset(data.rejections),
        ids=data.input_ids,
        steps_of=data.labels,
    )
    rejected = set(data.rejections)
    replayed = [
        _report(number, entry_id, step, rejected, from_cache=True)
        for number, (entry_id, step) in enumerate(zip(data.entry_ids, steps), 1)
        if number > data.after
    ]
    result = {'replayed': len(steps), 'reports': replayed}
    if len(steps) == len(data.texts):
        # nothing left to ask: the sheet built here is the final one,
        # stored at once (#202)
        earlier = reports(data.store_status)[: data.after]
        job = {**data.store_status, 'inputs': [*earlier, *replayed]}
        result['done'] = await _store(data, files, steps, job)
    return result


@activity.defn
async def prepare_input(data: PrepareInput) -> dict:
    """Whether the model must read this input: no answer to these words
    holds on the sheet the earlier inputs left (apply.py)."""
    from sand.sheet_edit.catalog import build

    files = await _read_files(data)
    steps = _apply_inputs_from_cache(files, data.texts[: data.number - 1], data)
    catalog = build(_sheet_before(files, steps))
    return {'read': _to_read(files, data, steps, catalog)}


@activity.defn
async def read_and_apply_input(data: ApplyInput) -> dict:
    """The reader's proposals for the input (unless a cached answer still
    holds), cached; the input applied (its confirmed edits are written)
    and what the user sees reported."""
    from sand.services.assistant_reader import (
        NOTE_TIMEOUT_S,
        ModelRefused,
        ReaderError,
        read,
    )
    from sand.sheet_edit.catalog import build
    from sand.sheet_edit.propose import outline, proposed, shown_position

    files = await _read_files(data)
    text = _text(data)
    before = _apply_inputs_from_cache(files, data.texts[: data.number - 1], data)
    state = _sheet_before(files, before)
    catalog = build(state)
    asked = _to_read(files, data, before, catalog)
    if asked:
        label = _step(data, catalog)
        try:
            answer = await read(
                common.assistant_reader(),
                text,
                outline(catalog),
                shown_position(label, catalog),
                called=None,
                timeout=NOTE_TIMEOUT_S,
            )
        except ModelRefused as exc:
            raise ApplicationError(
                f'input {data.number}: {exc}', non_retryable=True
            ) from exc
        except ReaderError as exc:  # unreachable, slow: the activity is retried
            raise ApplicationError(f'input {data.number}: {exc}') from exc
        proposal = proposed(answer, catalog)
        # what holds only on the sheet the model read is saved here: the
        # `old` check and where the named values sit
        saved = saved_answer(
            text, proposal, catalog, sha256(state), next_seq(files.cache.answers)
        )
        files.cache.add(cache_key(text, state, label), saved, data.job_id)
    step = _apply_inputs_from_cache(files, data.texts[: data.number], data)[-1]
    report = _report(
        data.number, data.entry_id, step, set(data.rejections), from_cache=not asked
    )
    await _write_input(files, data, report, step, asked=asked)
    return report


async def _write_input(
    files: '_Files', data: ApplyInput, report: Report, step: Step, *, asked: bool
) -> None:
    """The job's own cache file (with a new answer) and its status with
    this report: one request, one NOMAD run (#202). With the model's read
    as an event; a cached one was logged when it was asked."""
    from sand.services.assistant_reader import PROMPT_VERSION
    from sand.sheet_edit.events import read_event

    own = None
    if asked:
        # one writer per file, so another job on the upload cannot lose them
        own = llm_cache_json(
            files.cache.of_job(data.job_id), data.llm_model_name, cache_version()
        )
    now = datetime.now(timezone.utc)
    status = with_report(data.status, report, now)
    events = []
    if asked:
        events.append(
            read_event(
                report,
                step,
                job_id=data.job_id,
                user_id=data.user_id,
                model=data.llm_model_name,
                prompt_version=PROMPT_VERSION,
                at=now,
            )
        )
    collections = common.collections_service()
    async with collections.build_client(common.user_token(data.user_id)) as client:
        store = SheetStore(collections.writer, client, data.upload_id)
        try:
            # read back; a raise retries with the same answers
            await store.write(
                job_cache=(data.job_id, own) if own is not None else None,
                status=status,
                events=events,
                check=True,
            )
        except NotStored as why:
            raise ApplicationError(f'input {data.number}: {why}') from why


@activity.defn
async def store_final_sheet_and_changelog(data: StoreInput) -> dict:
    """Write the final sheet and the changelog that explains it; the two
    are checked against the original before anything is stored. With the
    shared cache and the completed status (`data.status`) in the same
    request: one NOMAD run, and no sheet without its changelog."""
    files = await _read_files(data)
    steps = _apply_inputs_from_cache(files, data.texts, data)
    return await _store(data, files, steps, data.status)


async def _store(
    data: JobInput, files: '_Files', steps: list[Step], job: JobFields
) -> Result:
    """The final sheet of `steps`, its changelog, the shared cache and
    the status, completed: in one request."""
    from sand.sheet_edit.catalog import build
    from sand.sheet_edit.changelog import (
        CheckFailed,
        changelog,
        check,
        to_json,
        written_now,
    )

    final = steps[-1].state if steps else files.original
    log = changelog(files.original, steps, files.confirmations, data.llm_model_name)
    try:
        check(files.original, final, log)
    except CheckFailed as why:
        raise ApplicationError(
            f'the final sheet does not match its changelog: {why}', non_retryable=True
        ) from why
    # a confirmation is bound to the words and the change as shown: an
    # input reworded, or a decision above that changed what it shows,
    # leaves it matching nothing, and the user should be told to look again
    ready = {key for step in steps for key in step.interpretation.ready}
    done: Result = {
        'final': sha256(final),
        'changed': final != files.original,
        'changes': len(log.entries),
        'stale_confirmations': len(set(files.confirmations) - ready),
        # the final sheet's catalog names the samples: an edit of the
        # Sample column is in it, a step's catalog is of the sheet before
        'written': written_now(log, build(final)),
    }
    from sand.services.assistant_reader import PROMPT_VERSION
    from sand.sheet_edit.events import run_event

    now = datetime.now(timezone.utc)
    status = completed(job, done, now)
    event = run_event(
        reports(status),
        steps,
        job_id=data.job_id,
        user_id=data.user_id,
        model=data.llm_model_name,
        prompt_version=PROMPT_VERSION,
        at=now,
    )
    collections = common.collections_service()
    async with collections.build_client(common.user_token(data.user_id)) as client:
        store = SheetStore(collections.writer, client, data.upload_id)
        # a retry after "completed" landed: a newer job may own the sheet
        # and the status now, and must not be overwritten
        if not still_ours(await store.status(), job):
            return done
        shared = await store.shared_cache()
        await store.write(
            final=final,
            changelog=to_json(log),
            status=status,
            shared_cache=_published(shared, files, data, steps),
            events=[event],
        )
        # the PUT only queues NOMAD's file update: read back (the reads
        # wait until it is done) before the job reports success
        await _check_stored(store, data, final, job)
        # only a job that asked the model has a file of its own; a
        # leftover is harmless, a failure here must not retry the above
        if files.cache.of_job(data.job_id).answers:
            try:
                await store.delete_job_cache(data.job_id)
            except Exception:
                activity.logger.warning(
                    'could not delete the cache file of job %s',
                    data.job_id,
                    exc_info=True,
                )
    return done


async def _check_stored(
    store: SheetStore, data: JobInput, final: bytes, job: JobFields
) -> None:
    """Raises (Temporal retries) unless the final sheet and the completed
    status are this job's. A newer job's status
    there means this one's was stored and the lock taken over; the job's
    own reservation still there means it was not."""
    stored = await store.final()
    current = await store.status()
    if not still_ours(current, job):
        return
    if (current or {}).get('job_id') != data.job_id or current.get(
        'phase'
    ) != 'completed':
        raise ApplicationError('NOMAD did not store the completed status')
    if stored is None or sha256(stored) != sha256(final):
        raise ApplicationError('NOMAD did not store the final sheet')


@activity.defn
async def write_edit_status(data: WriteStatusInput) -> None:
    collections = common.collections_service()
    async with collections.build_client(common.user_token(data.user_id)) as client:
        store = SheetStore(collections.writer, client, data.upload_id)
        if data.status.get('phase') == 'failed' and not still_ours(
            await store.status(), data.status
        ):
            # this job's end was stored and a newer job took over: its
            # status is not this failure's to replace
            return
        await store.write_status(data.status)


# --- the upload's files ----------------------------------------------------


@dataclass
class _Files:
    """One activity's view of the upload, read once at its start. The
    confirmations come with the job, not from the file (see JobInput)."""

    original: bytes
    cache: LlmCache
    confirmations: dict[str, Confirmation]


async def _drop_leftover_caches(data: EditInput, job_id: str | None = None) -> None:
    """The cache files of jobs that crashed (#203): one job runs at a
    time, but a job given up for an old status may still run on, so a
    file goes only once the workflows of its answers have ended.
    Best-effort: a file left behind costs nothing but space. `job_id`:
    the running job's (its workflow id) when not given."""
    collections = common.collections_service()
    try:
        own = job_id or activity.info().workflow_id
        async with collections.build_client(common.user_token(data.user_id)) as client:
            store = SheetStore(collections.writer, client, data.upload_id)
            for path in await store.other_job_caches(own):
                cached = await store.cache_at(path)
                jobs = {
                    entry.get('job')
                    for entry in ((cached or {}).get('proposals') or {}).values()
                    if isinstance(entry, dict)
                }
                if all([await _workflow_ended(j) for j in jobs if j]):
                    await store.delete_cache(path)
    except Exception:
        activity.logger.warning('could not drop leftover cache files', exc_info=True)


async def _workflow_ended(workflow_id: str) -> bool:
    """False while Temporal still runs it; raises when Temporal cannot
    tell (the file stays)."""
    from nomad.actions.client import get_client
    from temporalio.client import WorkflowExecutionStatus
    from temporalio.service import RPCError, RPCStatusCode

    client = await get_client()
    try:
        described = await client.get_workflow_handle(workflow_id).describe()
    except RPCError as exc:
        if exc.status == RPCStatusCode.NOT_FOUND:
            return True
        raise
    return described.status != WorkflowExecutionStatus.RUNNING


async def _read_files(data: JobInput) -> _Files:
    """The shared cache under the job's own: what this job got wins over
    what earlier jobs published."""

    collections = common.collections_service()
    async with collections.build_client(common.user_token(data.user_id)) as client:
        store = SheetStore(collections.writer, client, data.upload_id)
        original = await store.original()
        shared = await store.shared_cache()
        own = await store.job_cache(data.job_id)
    if original is None:
        raise ApplicationError(
            'the sheet to edit is gone from the collection', non_retryable=True
        )
    version = cache_version()
    cache = load_llm_cache(shared, data.llm_model_name, version, data.job_id)
    cache.update(load_llm_cache(own, data.llm_model_name, version, data.job_id))
    return _Files(
        original,
        cache,
        load_confirmations(data.confirmations),  # collect checked them
    )


def _published(
    shared: dict | None, files: _Files, data: JobInput, steps: list[Step]
) -> dict:
    """The shared cache with the job's readable answers, for later jobs.
    Two jobs publishing at once can lose each other's entries, which
    costs a later job model calls, not a result."""
    version = cache_version()
    merged = load_llm_cache(shared, data.llm_model_name, version, data.job_id)
    merged.update(files.cache.of_job(data.job_id, readable_only=True))
    merged = merged.trimmed({step.answer for step in steps})
    return llm_cache_json(merged, data.llm_model_name, version)


# --- the state chain ----------------------------------------------------------


def _text(data: PrepareInput) -> str:
    if data.number > len(data.texts):
        raise ApplicationError(
            f'input {data.number} of {len(data.texts)} does not exist',
            non_retryable=True,
        )
    return data.texts[data.number - 1]


def _step(data: PrepareInput, catalog: Catalog) -> str:
    """The step the input was made on, '' when its label is none of the
    sheet's."""
    from sand.sheet_edit.propose import known_step

    return known_step(data.labels[data.number - 1], catalog)


def _apply_inputs_from_cache(
    files: _Files, texts: list[str], data: JobInput
) -> list[Step]:
    """The inputs applied in order, every proposal from the cache: the
    model is asked by the workflow, never from here."""
    return apply_all(
        files.original,
        texts,
        _never_asked,
        set(files.confirmations),
        files.cache.answers,
        rejected=frozenset(data.rejections),
        ids=data.input_ids[: len(texts)],
        steps_of=data.labels[: len(texts)],
    )


def _to_read(
    files: _Files, data: PrepareInput, before: list[Step], catalog: Catalog
) -> bool:
    """No answer holds on the input's sheet."""
    state = _sheet_before(files, before)
    return (
        lookup(
            files.cache.answers,
            _text(data),
            sha256(state),
            catalog,
            _step(data, catalog),
        )
        is None
    )


def _sheet_before(files: _Files, before: list[Step]) -> bytes:
    """The preview the next input is read on."""
    return before[-1].preview if before else files.original


def _never_asked(text: str, catalog: Catalog) -> ProposedEdits:
    # inputs run in order and each is cached before the next starts, so a
    # miss means the cache file was lost under a running job
    raise ApplicationError(
        f'an earlier input ({text[:60]!r}) has no cached proposal; run again',
        non_retryable=True,
    )


def _report(
    number: int,
    entry_id: str,
    step: Step,
    rejected: set[str],
    *,
    from_cache: bool,
) -> Report:
    """One input as the GUI shows it: the preview, and each edit that may
    be confirmed with its key."""
    from sand.sheet_edit.ground import Grounded, Refused
    from sand.sheet_edit.preview import edit_lines, edit_summary

    catalog = step.interpretation.catalog
    results = step.interpretation.results
    written = {(c.row, c.column) for c in step.written if c.field == 'value'}
    return {
        'input': number,
        'entry_id': entry_id,
        'text': step.text,
        'from_cache': from_cache,
        'preview': step.interpretation.preview,
        'ready': [
            {
                'key': key,
                'line': edit_lines(edit, catalog)[0],
                **edit_summary(edit, catalog),
                # word checks: shown on the edit
                'checks': list(edit.checks),
            }
            for key, edit in step.interpretation.ready.items()
        ],
        # written; `held` waits for the inputs above (apply.py)
        'confirmed': [key for key in step.confirmed if key not in step.held],
        'held': list(step.held),
        # as this run knew them: one rejected or taken back since changes
        # the preview of every input after it
        'rejected': [key for key in step.interpretation.ready if key in rejected],
        # what the job could not settle (disputed, ambiguous, not found)
        'unresolved': len(step.interpretation.proposal.unresolved),
        # edits a check refused, and edits the sheet already holds
        'not_applied': sum(isinstance(r, Refused) for r in results),
        'unchanged': sum(isinstance(r, Grounded) and not r.rows for r in results),
        'cells_written': len(written),
        'refused': step.refused,
    }
