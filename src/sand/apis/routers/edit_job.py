"""The edit job: start it, poll it."""

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from sand.apis.deps import get_bearer_token
from sand.apis.shared.http import (
    collections_service,
    http_error,
    inputs_service,
    sending_service,
    who_am_i,
)
from sand.apis.shared.job_guard import not_while_running, refuse_sent, upload_lock
from sand.apis.shared.sheet_files import stored_status
from sand.models.input_collections import JobResponse
from sand.rules.job_status import Status, failed, is_of, reports, starting
from sand.services.input_collections import InputCollectionsService
from sand.services.nomad_api import NomadAPIError
from sand.sheet_store import SheetStore

router = APIRouter()


async def _user_id(client) -> str:
    return (await who_am_i(client))['user_id']


async def _start_action(action_id: str, data) -> str:
    # the async variant: the sync one blocks the API event loop while
    # it sets up its Mongo/Temporal infrastructure
    from nomad.actions.manager import start_action_async

    return await start_action_async(action_id=action_id, data=data)


async def _release_reservation(
    collections: InputCollectionsService, token: str, upload_id: str, status: Status
) -> None:
    """A start that failed must not block retries until the staleness
    timeout; a NOMAD error here is secondary to the one being reported.
    Accepted: a start that raised after Temporal did create the workflow
    opens the guard while that job runs."""
    try:
        async with collections.build_client(token) as client:
            await SheetStore(collections.writer, client, upload_id).write_status(status)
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
    collections = collections_service(request)
    input_service = inputs_service(request)
    token = get_bearer_token(request)

    async with upload_lock(upload_id):
        try:
            async with collections.build_client(token) as client:
                await refuse_sent(
                    sending_service(request), client, upload_id, collection_entry_id
                )
                store = SheetStore(collections.writer, client, upload_id)
                status = await store.status()
                not_while_running(status, 'wait for it to finish')
                original = await store.original()
                if original is None:
                    raise HTTPException(
                        status_code=404,
                        detail='no sheet was uploaded here',
                    )
                inputs = await input_service.collect_inputs(
                    client, upload_id, collection_entry_id=collection_entry_id
                )
                # with every update deleted, a job still writes the
                # original back over the last job's sheet
                last = reports(status) if is_of(status, collection_entry_id) else []
                if not inputs and not last:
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
                now = datetime.now(timezone.utc)
                reserved = starting(collection_entry_id, last, now)
                await store.write_status(reserved)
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
            now = datetime.now(timezone.utc)
            released = failed(starting(collection_entry_id, last, now), error)
            await _release_reservation(collections, token, upload_id, released)
            raise HTTPException(status_code=502, detail=error) from exc
    return JobResponse(job_id=job_id)


async def _read_edit_status(
    collections: InputCollectionsService,
    token: str,
    upload_id: str,
    collection_entry_id: str,
) -> Status:
    try:
        async with collections.build_client(token) as client:
            store = SheetStore(collections.writer, client, upload_id)
            return await stored_status(store, collection_entry_id)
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
        collections_service(request),
        get_bearer_token(request),
        upload_id,
        collection_entry_id,
    )
