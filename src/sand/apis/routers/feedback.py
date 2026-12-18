"""The "Something's wrong" reports."""

from datetime import datetime, timezone

from fastapi import APIRouter, Request

from sand import feedback
from sand.apis.deps import get_bearer_token
from sand.apis.shared.http import (
    collections_service,
    http_error,
    inputs_service,
    user_name,
    who_am_i,
)
from sand.models.input_collections import FeedbackRequest, FeedbackResponse
from sand.rules.job_status import is_of
from sand.services.nomad_api import NomadAPIError
from sand.sheet_store import SheetStore

router = APIRouter()


@router.post(
    '/input-collections/{upload_id}/feedback',
    status_code=201,
    response_model=FeedbackResponse,
)
async def send_feedback(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
    body: FeedbackRequest,
) -> FeedbackResponse:
    """Store a "Something's wrong" report in the sheet's upload, with a
    snapshot of what the user saw. With `edit`, the report is about one
    proposed edit; nothing is written to or withheld from the sheet."""
    collections = collections_service(request)
    input_service = inputs_service(request)
    token = get_bearer_token(request)

    at = datetime.now(timezone.utc)
    try:
        async with collections.build_client(token) as client:
            store = SheetStore(collections.writer, client, upload_id)
            me = await who_am_i(client)
            name = inputs = status = confirmed = context_error = None
            try:
                name = await collections.input_collection_name(
                    client, upload_id, collection_entry_id
                )
                inputs = await input_service.collect_inputs(
                    client, upload_id, collection_entry_id
                )
                status = await store.status(wait=False)
                if not is_of(status, collection_entry_id):
                    status = None
                try:
                    confirmed = await store.confirmations(wait=False)
                except ValueError:
                    confirmed = None  # damaged: the report is made all the same
            except NomadAPIError as exc:
                context_error = str(exc)
            edit = None
            if body.edit is not None:
                edit = {
                    'key': body.edit.key,
                    'reason': body.edit.reason,
                    'confirmed': body.edit.key in (confirmed or {}),
                    'proposed': feedback.proposed_edit(status, body.edit.key),
                }
            report = feedback.report(
                at=at,
                by=user_name(me),
                what_wrong=body.what_wrong,
                expected=body.expected,
                page=body.page,
                client={
                    'user_agent': body.user_agent,
                    'recent_errors': body.recent_errors,
                },
                sheet={
                    'upload_id': upload_id,
                    'collection_entry_id': collection_entry_id,
                    'name': name,
                },
                inputs=inputs,
                status=status,
                confirmations=confirmed,
                context_error=context_error,
                edit=edit,
            )
            file = feedback.report_file(at)
            await store.write_feedback(file, report)
    except NomadAPIError as exc:
        raise http_error(exc) from exc
    return FeedbackResponse(file=file)
