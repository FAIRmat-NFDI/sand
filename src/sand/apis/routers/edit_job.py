"""The edit job: start it, poll it."""

from fastapi import APIRouter, HTTPException, Request

from sand.apis.deps import get_bearer_token
from sand.apis.shared.http import http_error, voice_service, who_am_i
from sand.apis.shared.job_guard import not_while_running, upload_lock
from sand.apis.shared.sheet_files import stored_status
from sand.models.input_collections import JobResponse
from sand.rules.job_status import reservation
from sand.services.nomad_api import NomadAPIError
from sand.services.voice_eln import VoiceElnService
from sand.sheet_edit.session import ORIGINAL_FILE, STATUS_FILE

router = APIRouter()


async def _user_id(client) -> str:
    return (await who_am_i(client))['user_id']


async def _start_action(action_id: str, data) -> str:
    # the async variant: the sync one blocks the API event loop while
    # it sets up its Mongo/Temporal infrastructure
    from nomad.actions.manager import start_action_async

    return await start_action_async(action_id=action_id, data=data)


async def _release_reservation(
    voice: VoiceElnService, token: str, upload_id: str, file: str, status: dict
) -> None:
    """A start that failed must not block retries until the staleness
    timeout; a NOMAD error here is secondary to the one being reported.
    Accepted: a start that raised after Temporal did create the workflow
    opens the guard while that job runs."""
    try:
        async with voice.build_client(token) as client:
            await voice.writer.write_json(client, upload_id, file, status)
    except NomadAPIError:
        pass


@router.post('/input-collections/{upload_id}/edit-async', response_model=JobResponse)
async def start_edit_async(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> JobResponse:
    """Start the edit job: every input interpreted against the uploaded
    sheet, the confirmed edits written. Poll /edit-status for progress."""
    voice = voice_service(request)
    token = get_bearer_token(request)

    async with upload_lock(upload_id):
        try:
            async with voice.build_client(token) as client:
                status = await voice.writer.read_json(client, upload_id, STATUS_FILE)
                not_while_running(status, 'wait for it to finish')
                original = await voice.writer.read_raw_file(
                    client, upload_id, ORIGINAL_FILE
                )
                if original is None:
                    raise HTTPException(
                        status_code=404,
                        detail='no sheet was uploaded here',
                    )
                inputs = await voice.collect_inputs(
                    client, upload_id, collection_entry_id=collection_entry_id
                )
                # with every update deleted, a job still writes the
                # original back over the last job's sheet
                read_before = (
                    status is not None
                    and status.get('collection_entry_id') == collection_entry_id
                    and bool(status.get('inputs'))
                )
                if not inputs and not read_before:
                    raise HTTPException(
                        status_code=422, detail='nothing to apply: add an update first'
                    )
                pending = [i for i in inputs if i.text is None]
                if pending:
                    raise HTTPException(
                        status_code=422,
                        detail=f'{len(pending)} input(s) not transcribed or '
                        'processed yet; try again in a moment',
                    )
                user_id = await _user_id(client)
                # the last run's reports stay shown until the job's own
                # replace them; nothing is decided on them while it starts
                last = status.get('inputs', []) if read_before else []
                await voice.writer.write_json(
                    client,
                    upload_id,
                    STATUS_FILE,
                    reservation(collection_entry_id, 'starting', inputs=last),
                )
        except NomadAPIError as exc:
            raise http_error(exc) from exc

        from sand.actions.edit.models import EditInput

        try:
            job_id = await _start_action(
                'sand.actions.edit:edit_action_entry_point',
                EditInput(
                    upload_id=upload_id,
                    user_id=user_id,
                    collection_entry_id=collection_entry_id,
                ),
            )
        except Exception as exc:
            error = f'could not start the edit job: {exc}'
            await _release_reservation(
                voice,
                token,
                upload_id,
                STATUS_FILE,
                reservation(collection_entry_id, 'failed', error=error, inputs=last),
            )
            raise HTTPException(status_code=502, detail=error) from exc
    return JobResponse(job_id=job_id)


async def _read_edit_status(
    voice: VoiceElnService, token: str, upload_id: str, collection_entry_id: str
) -> dict:
    try:
        async with voice.build_client(token) as client:
            return await stored_status(client, voice, upload_id, collection_entry_id)
    except NomadAPIError as exc:
        raise http_error(exc) from exc


@router.get('/input-collections/{upload_id}/edit-status')
async def edit_status(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> dict:
    """The edit job's progress: the status file the workflow writes."""
    return await _read_edit_status(
        voice_service(request),
        get_bearer_token(request),
        upload_id,
        collection_entry_id,
    )
