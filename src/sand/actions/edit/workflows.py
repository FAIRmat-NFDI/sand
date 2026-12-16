"""The sheet-editing orchestrator: every input of the collection, in
order, each interpreted against the sheet the earlier ones left.

    (the API's reservation "starting" stands until the first status)
    activity collect_edit_inputs ──▶ {texts[n], input_entry_ids, model}
    activity replay_cached_inputs ──▶ the leading inputs the model already
        answered on their sheet, applied in one go: r reports; with r = n
        the final sheet stored there too, and the job is done
    status "interpreting r/n"
      per input k > r, IN ORDER (input k reads the sheet after k-1):
        activity prepare_input(k) ──▶ cached, or the two prompts
        to ask: a status "asking k" (the page's spinner); cached: a
        status only if the last is older than HEARTBEAT
        two child ExtractionWorkflows IN PARALLEL (the two opinions)
        activity agree_cache_and_apply_input(k, answers)
            ──▶ the user's preview, edits ready to confirm, confirmed ones
            written; its cache file and status "interpreting k/n" in one
            request
        activity replay_cached_inputs(after k) ──▶ the inputs after k whose
            answers still hold, in one go (an input changed above re-reads
            only what it touches); with all of them, the sheet stored there
    activity store_final_sheet_and_changelog ──▶ changelog checked; the sheet,
        changelog, cache and status "completed" {final, changed, changes,
        written} stored in one request
    on ANY failure: status "failed" {error}, then re-raise

A model answer the child cannot get (its error message) is one input's
problem: that input is shown as unreadable and the job goes on. An
activity or child that fails outright fails the job. The browser's only
bridge to all of this is the status file in the upload. A rerun costs
model calls only for inputs whose cached answers no longer hold
(apply.py `lookup`); the cached ones are replayed in one activity.
"""

import asyncio
import json
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

with workflow.unsafe.imports_passed_through():
    from sand.actions.common import LLM_CHILD_TIMEOUT, LLM_TASK_QUEUE, error_message
    from sand.actions.edit.activities import (
        agree_cache_and_apply_input,
        collect_edit_inputs,
        prepare_input,
        replay_cached_inputs,
        store_final_sheet_and_changelog,
        write_edit_status,
    )
    from sand.actions.edit.models import (
        ApplyInput,
        EditInput,
        JobInput,
        LlmAnswer,
        PrepareInput,
        ReplayInput,
        StoreInput,
        WriteStatusInput,
    )
    from sand.rules.job_status import (
        JobFields,
        Report,
        Status,
        failed,
        interpreting,
        writing_sheet,
    )
    from sand.sheet_edit.resolve import PROMPT_VERSION

# the two opinions must differ by what they read, not by chance
TEMPERATURE = 0
# a status at least this often while notes are read: the API takes a
# status older than STALE_JOB_S (30 min) for a dead job and opens the lock
HEARTBEAT = timedelta(minutes=5)


@workflow.defn
class EditSheetWorkflow:
    @workflow.run
    async def run(self, data: EditInput) -> dict:  # noqa: PLR0915
        job_id = workflow.info().workflow_id
        reports: list[Report] = []  # one per finished input, in order
        # when the status was last written; the API's reservation is
        # written just before the job starts
        last_written = [workflow.info().start_time]

        def job_now(model: str | None = None) -> JobFields:
            fields: JobFields = {
                'job_id': job_id,
                'collection_entry_id': data.collection_entry_id,
                'started_at': workflow.info().start_time.isoformat(),
                'updated_at': workflow.now().isoformat(),
                'prompt_version': PROMPT_VERSION,
                'temperature': TEMPERATURE,
                'inputs': list(reports),
            }
            if model is not None:
                fields['model'] = model
            return fields

        async def write(status: Status) -> None:
            await workflow.execute_activity(
                write_edit_status,
                WriteStatusInput(
                    upload_id=data.upload_id,
                    user_id=data.user_id,
                    status=status,
                ),
                start_to_close_timeout=timedelta(minutes=2),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            last_written[0] = workflow.now()

        async def heartbeat(status: Status) -> None:
            """A status only when the last one is getting old: progress is
            told by the writes of each input."""
            if workflow.now() - last_written[0] >= HEARTBEAT:
                await write(status)

        try:
            # the reservation says "starting" until the first note is read
            # or the job is done
            collected = await workflow.execute_activity(
                collect_edit_inputs,
                data,
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            job = JobInput(
                upload_id=data.upload_id,
                user_id=data.user_id,
                job_id=job_id,
                llm_model_name=collected['llm_model_name'],
                texts=collected['texts'],
                confirmations=collected['confirmations'],
                rejections=collected['rejections'],
                input_ids=collected['input_entry_ids'],
                labels=collected['labels'],
            )
            total = len(job.texts)
            if len(collected['input_entry_ids']) != total:
                raise ApplicationError(
                    'inputs and entry ids differ', non_retryable=True
                )
            # every input cached: the replay stores the sheet too
            replay = await self._replay_cached(
                job,
                collected['input_entry_ids'],
                job_now(job.llm_model_name),
            )
            replayed = replay['replayed']
            reports.extend(replay['reports'])
            if 'done' in replay:
                return {'job_id': job_id, 'inputs': reports, **replay['done']}
            # the page counts from the inputs replayed at the start
            at_start = replayed

            def progress(done: int, asking: str | None = None) -> Status:
                return interpreting(
                    job_now(job.llm_model_name),
                    total=total,
                    replayed=at_start,
                    done=done,
                    asking=asking,
                )

            await write(progress(replayed))

            for number, entry_id in enumerate(collected['input_entry_ids'], 1):
                if number <= replayed:
                    continue
                prepared = await workflow.execute_activity(
                    prepare_input,
                    PrepareInput(**job.model_dump(), number=number),
                    start_to_close_timeout=timedelta(minutes=5),
                    retry_policy=RetryPolicy(maximum_attempts=3),
                )
                if len(prepared['prompts']) not in (0, 2):
                    raise ApplicationError(
                        f'input {number}: {len(prepared["prompts"])} prompts, not 2',
                        non_retryable=True,
                    )
                if prepared['prompts']:
                    # the page's "Reading..." goes on this input only: one
                    # whose answer is reused is not read by the model (#217)
                    await write(progress(number - 1, asking=entry_id))
                else:
                    # the API's staleness guard must not open while one
                    # input is being worked on
                    await heartbeat(progress(number - 1))
                # the two opinions at once; none when the proposal is cached
                answers = await asyncio.gather(
                    *(
                        self._ask(
                            prompt, job.llm_model_name, f'{job_id}-input{number}-{name}'
                        )
                        for name, prompt in zip(('a', 'b'), prepared['prompts'])
                    )
                )
                # the report goes with its cache file and the status, one write
                report = await workflow.execute_activity(
                    agree_cache_and_apply_input,
                    ApplyInput(
                        **job.model_dump(),
                        number=number,
                        entry_id=entry_id,
                        answers=list(answers),
                        status=progress(number),
                    ),
                    start_to_close_timeout=timedelta(minutes=5),
                    retry_policy=RetryPolicy(maximum_attempts=3),
                )
                reports.append(report)
                last_written[0] = workflow.now()
                if number < total:
                    # the inputs after it whose answers still hold: one step,
                    # and with all of them the sheet stored too
                    more = await self._replay_cached(
                        job,
                        collected['input_entry_ids'],
                        job_now(job.llm_model_name),
                        after=number,
                    )
                    reports.extend(more['reports'])
                    replayed = more['replayed']
                    if 'done' in more:
                        return {'job_id': job_id, 'inputs': reports, **more['done']}

            await heartbeat(writing_sheet(job_now(job.llm_model_name)))
            # the completed status goes with the final sheet, in one write
            done = await workflow.execute_activity(
                store_final_sheet_and_changelog,
                StoreInput(**job.model_dump(), status=job_now(job.llm_model_name)),
                start_to_close_timeout=timedelta(minutes=15),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            return {'job_id': job_id, 'inputs': reports, **done}
        except Exception as exc:
            # make the failure visible to the poll, then re-raise so Temporal
            # records the real error; best-effort, never masks the original
            try:
                await write(failed(job_now(), error_message(exc)))
            except Exception:
                workflow.logger.exception('could not write the failed status')
            raise

    @staticmethod
    async def _replay_cached(
        job: JobInput, entry_ids: list[str], store_status: JobFields, after=0
    ) -> dict:
        """The leading cached inputs; with every input cached, the final
        sheet stored too with `store_status` (`done`). The first `after`
        inputs are reported already: only the ones after them are."""
        total = len(job.texts)
        replay = await workflow.execute_activity(
            replay_cached_inputs,
            ReplayInput(
                **job.model_dump(),
                entry_ids=entry_ids,
                store_status=store_status,
                after=after,
            ),
            start_to_close_timeout=timedelta(minutes=5),
            retry_policy=RetryPolicy(maximum_attempts=3),
        )
        replayed = replay['replayed']
        # the inputs up to `after` were read in this job: they are cached
        if not after <= replayed <= total or len(replay['reports']) != replayed - after:
            raise ApplicationError(
                f'replayed {replayed} of {total} inputs with '
                f'{len(replay["reports"])} reports',
                non_retryable=True,
            )
        return replay

    @staticmethod
    async def _ask(prompt: dict, model: str, child_id: str) -> LlmAnswer:
        """One opinion from nomad-llm-extraction's ExtractionWorkflow. The
        prompt is passed prebuilt, so the model reads exactly what
        resolve.py composed; the child parses and schema-checks the
        answer and retries with the error a few times. An answer it
        reports it could not get is this input's problem; a child that
        fails outright (no worker, provider down) raises and fails the
        job, so nothing is cached as unreadable for an infrastructure
        error."""
        result = await workflow.execute_child_workflow(
            'ExtractionWorkflow',
            {
                'prompt': f'{prompt["system"]}\n\n{prompt["text"]}',
                'extraction_schema': prompt['schema'],
                # no api_key: the child's engine reads the provider env var
                'llm_engine_config': {'model_name': model},
                'llm_engine_optional_params': {'temperature': TEMPERATURE},
            },
            id=child_id,
            task_queue=LLM_TASK_QUEUE,
            execution_timeout=LLM_CHILD_TIMEOUT,
        )
        if result.get('err_message'):
            return LlmAnswer(error=result['err_message'])
        # the child hands back the parsed JSON; read_answer wants the text
        return LlmAnswer(text=json.dumps(result.get('extracted_data')))
