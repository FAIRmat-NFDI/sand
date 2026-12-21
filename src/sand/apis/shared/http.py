"""What the endpoints share: the service, errors, uploads, the user."""

import json

from fastapi import HTTPException, Request, UploadFile

from sand.models.input_collections import SentSheetModel
from sand.services.input_collections import InputCollectionsService
from sand.services.inputs import InputsService
from sand.services.nomad_api import NomadAPIError, NomadAuthError, check_response
from sand.services.sending import SendingService, SentBatch

# Keep in sync with MAX_UPLOAD_SIZE in apis/static/record.js.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


CLIENT_ERROR_STATUSES = (400, 404, 409)


def collections_service(request: Request) -> InputCollectionsService:
    return request.app.state.collections


def inputs_service(request: Request) -> InputsService:
    return request.app.state.inputs


def sending_service(request: Request) -> SendingService:
    return request.app.state.sending


def http_error(exc: NomadAPIError) -> HTTPException:
    if isinstance(exc, NomadAuthError):
        # 401: the login is gone; 403: it is not allowed (no write access, a
        # published upload), which the page must not take for a logout
        return HTTPException(status_code=exc.status_code, detail=nomad_detail(exc))
    if exc.status_code in CLIENT_ERROR_STATUSES:
        return HTTPException(status_code=exc.status_code, detail=nomad_detail(exc))
    return HTTPException(status_code=502, detail=str(exc))


def nomad_detail(exc: NomadAPIError) -> str:
    """The human-readable message: NOMAD errors carry a raw JSON body."""
    try:
        body = json.loads(exc.detail)
    except ValueError:
        return exc.detail
    if isinstance(body, dict) and isinstance(body.get('detail'), str):
        return body['detail']
    return exc.detail


async def read_upload(file: UploadFile) -> bytes:
    buf = bytearray()
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail='File too large (max 25 MB)')
    if not buf:
        raise HTTPException(status_code=400, detail='Uploaded file is empty')
    return bytes(buf)


def entry_response(
    collections: InputCollectionsService, upload_id: str, entry_id: str
) -> dict:
    return {
        'upload_id': upload_id,
        'entry_id': entry_id,
        'entry_url': collections.entry_url(upload_id, entry_id),
    }


async def who_am_i(client) -> dict:
    me = await client.get('/users/me')
    check_response(me, step='whoami')
    return me.json()


def user_name(me: dict) -> str:
    """Who a decision or report is by."""
    return me.get('username') or me.get('name') or me['user_id']


def sent_model(
    collections: InputCollectionsService, sent: SentBatch | None
) -> SentSheetModel | None:
    if sent is None:
        return None
    return SentSheetModel(
        upload_id=sent.upload_id,
        entry_id=sent.entry_id,
        upload_url=collections.upload_url(sent.upload_id),
        name=sent.name,
    )
