"""A sheet's content: the view on the page and the downloads."""

import asyncio
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response

from sand.apis.deps import get_bearer_token
from sand.apis.shared.http import http_error, inputs_service, voice_service
from sand.apis.shared.sheet_files import final_sheet
from sand.rules.job_status import is_of, job_running
from sand.services.nomad_api import XLSX_CONTENT_TYPE, NomadAPIError
from sand.sheet_edit import catalog, changelog, view
from sand.sheet_edit.session import (
    CHANGELOG_FILE,
    FINAL_FILE,
    ORIGINAL_FILE,
    STATUS_FILE,
)
from sand.sheet_edit.workbook import sha256

router = APIRouter()


@router.get('/input-collections/{upload_id}/sheet-view')
async def sheet_view(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> dict:
    """The sheet as the page shows it (`sheet_edit.view.sheet_view`, plus
    `source` and `sha256` of the file it was built from). Built from the
    edited sheet when the stored sheet and changelog hold together with
    the original by their hashes and the job that wrote them was this
    collection's; from the uploaded sheet otherwise, with a warning
    saying why. Reads do not wait for processing: the page polls this."""
    voice = voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            original = await voice.writer.read_raw_file(
                client, upload_id, ORIGINAL_FILE, wait=False
            )
            if original is None:
                raise HTTPException(
                    status_code=404, detail='this sheet was not uploaded here'
                )
            final = await voice.writer.read_raw_file(
                client, upload_id, FINAL_FILE, wait=False
            )
            raw_log = status = None
            if final is not None:
                raw_log = await voice.writer.read_raw_file(
                    client, upload_id, CHANGELOG_FILE, wait=False
                )
                status = await voice.writer.read_json(
                    client, upload_id, STATUS_FILE, wait=False
                )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    sheet, log = changelog.current_sheet(original, final, raw_log)
    warning = None
    if final is not None and log is None:
        warning = (
            'an edit job is writing the sheet; this is the uploaded sheet'
            if job_running(status)
            else 'the edited sheet stored with this upload does not match '
            'its changelog; this is the uploaded sheet'
        )
    elif (
        log is not None
        and status is not None
        and not is_of(status, collection_entry_id)
    ):
        # the sheet files are the upload's; the edits came from another
        # collection's updates, so they are not this sheet's
        sheet, log = original, None
        warning = (
            "another sheet's job wrote this upload's edited sheet; "
            'this is the uploaded sheet'
        )
    built = await asyncio.to_thread(lambda: view.sheet_view(catalog.build(sheet), log))
    if warning:
        built['warnings'].append(warning)
    return {
        'source': 'uploaded' if log is None else 'edited',
        'sha256': sha256(sheet),
        **built,
    }


@router.get('/input-collections/{upload_id}/original-sheet')
async def download_original_sheet(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> Response:
    """The sheet as uploaded, under the uploaded file's name (kept in the
    collection's description); under the sheet's name with
    "(original)" when that is gone or not a file name any more. Both
    were written at the upload: read at once, a running job's writes
    must not hold this up."""
    voice = voice_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            sheet = await voice.writer.read_raw_file(
                client, upload_id, ORIGINAL_FILE, wait=False
            )
            if sheet is None:
                raise HTTPException(
                    status_code=404,
                    detail='no sheet was uploaded here',
                )
            file_name = await voice.input_collection_description(
                client, upload_id, collection_entry_id, wait=False
            )
            if not file_name.lower().endswith('.xlsx'):
                name = await voice.input_collection_name(
                    client, upload_id, collection_entry_id
                )
                file_name = f'{name} (original).xlsx'
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return Response(
        content=sheet,
        media_type=XLSX_CONTENT_TYPE,
        headers={'Content-Disposition': _attachment(file_name)},
    )


@router.get('/input-collections/{upload_id}/final-sheet')
async def download_final_sheet(
    upload_id: str,
    request: Request,
    collection_entry_id: str,
) -> Response:
    """The sheet as an xlsx download under the sheet's name (`final_sheet`)."""
    voice = voice_service(request)
    input_service = inputs_service(request)
    token = get_bearer_token(request)

    try:
        async with voice.build_client(token) as client:
            sheet = await final_sheet(
                client, voice, input_service, upload_id, collection_entry_id
            )
            name = await voice.input_collection_name(
                client, upload_id, collection_entry_id
            )
    except NomadAPIError as exc:
        raise http_error(exc) from exc

    return Response(
        content=sheet,
        media_type=XLSX_CONTENT_TYPE,
        headers={'Content-Disposition': _attachment(f'{name}.xlsx')},
    )


def _attachment(filename: str) -> str:
    """Headers are latin-1: an ASCII fallback plus the real name encoded
    (RFC 6266), so a sheet named in any script downloads."""
    ascii_name = ''.join(
        c if c.isascii() and c.isprintable() and c not in '"\\' else '_'
        for c in filename
    )
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename, safe="")}'
