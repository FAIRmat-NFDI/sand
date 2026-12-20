"""Generic NOMAD REST API plumbing: client, errors, refs, URLs, raw files."""

import asyncio
import io
import json
import time
import zipfile
from dataclasses import dataclass
from http import HTTPStatus
from urllib.parse import quote, urlparse, urlunparse

import httpx

# Lowest HTTP status code that counts as an error response.
HTTP_ERROR_STATUS = 400

XLSX_CONTENT_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def gui_upload_url(base_url: str, upload_id: str) -> str:
    """The new NOMAD GUI's page of an upload (a "project" there), built
    from the API base URL.

    Not the classic GUI: when it starts it deletes the Authorization cookie
    of the new GUI, which is the login sand uses.
    """
    parsed = urlparse(base_url)
    path = parsed.path.rstrip('/')
    for suffix in ('/api/v1', '/api'):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break
    gui_base = urlunparse((parsed.scheme, parsed.netloc, f'{path}/gui/v2', '', '', ''))
    return f'{gui_base}/projects/{upload_id}'


def gui_entry_url(base_url: str, upload_id: str, entry_id: str) -> str:
    """The new NOMAD GUI's page of one entry."""
    return f'{gui_upload_url(base_url, upload_id)}/entries/{entry_id}'


def entry_ref(upload_id: str, entry_id: str) -> str:
    """The reference string NOMAD's entry references use."""
    return f'../uploads/{upload_id}/archive/{entry_id}#/data'


def entry_id_from_ref(ref: str) -> str:
    """The entry id inside a '../uploads/{uid}/archive/{eid}#/data' reference."""
    _, sep, rest = str(ref).partition('/archive/')
    entry_id = rest.split('#', 1)[0].strip('/')
    if not sep or not entry_id or '/' in entry_id:
        raise NomadAPIError(
            0, f'Unparseable entry reference: {ref!r}', step='entry_ref'
        )
    return entry_id


def upload_id_from_ref(ref: str) -> str:
    """The upload id inside a '../uploads/{uid}/archive/{eid}#/data' reference."""
    head, sep, _ = str(ref).partition('/archive/')
    upload_id = head.rpartition('/uploads/')[2]
    if not sep or not upload_id or '/' in upload_id:
        raise NomadAPIError(
            0, f'Unparseable entry reference: {ref!r}', step='entry_ref'
        )
    return upload_id


class NomadAPIError(Exception):
    def __init__(self, status_code: int, detail: str, step: str) -> None:
        self.status_code = status_code
        self.detail = detail
        self.step = step
        super().__init__(f'NOMAD API error at {step} ({status_code}): {detail}')


class NomadAuthError(NomadAPIError):
    pass


def build_client(base_url: str, token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base_url,
        headers={
            'Authorization': f'Bearer {token}',
            'Accept': 'application/json',
        },
        timeout=httpx.Timeout(30.0),
    )


def check_response(response: httpx.Response, step: str) -> None:
    if response.status_code in (401, 403):
        raise NomadAuthError(response.status_code, response.text, step=step)
    if response.status_code >= HTTP_ERROR_STATUS:
        raise NomadAPIError(response.status_code, response.text, step=step)


async def upload_name(client: httpx.AsyncClient, upload_id: str) -> str | None:
    """The upload's name, the project name in NOMAD's GUI; None if the
    upload is gone."""
    response = await client.get(f'/uploads/{upload_id}')
    if response.status_code == HTTPStatus.NOT_FOUND:
        return None
    check_response(response, step='upload_name')
    return response.json().get('data', {}).get('upload_name') or ''


async def create_upload(
    client: httpx.AsyncClient, upload_name: str | None = None
) -> str:
    params = {'upload_name': upload_name} if upload_name else None
    response = await client.post('/uploads', params=params)
    check_response(response, step='create_upload')
    try:
        return response.json()['upload_id']
    except (ValueError, TypeError, KeyError):
        raise NomadAPIError(
            0,
            f'Expected JSON with upload_id, got: {response.text[:500]}',
            step='create_upload',
        )


async def delete_upload(client: httpx.AsyncClient, upload_id: str) -> None:
    """Already gone is fine. NOMAD refuses while the upload processes."""
    response = await client.delete(f'/uploads/{upload_id}')
    if response.status_code == HTTPStatus.NOT_FOUND:
        return
    check_response(response, step='delete_upload')


async def entry_mainfile(
    client: httpx.AsyncClient, upload_id: str, entry_id: str, step: str
) -> str:
    response = await client.post(
        '/entries/query',
        json={
            'owner': 'visible',
            'query': {'entry_id': entry_id, 'upload_id': upload_id},
            'required': {'include': ['mainfile']},
            'pagination': {'page_size': 1},
        },
    )
    check_response(response, step=step)
    entries = response.json().get('data', [])
    if not entries:
        raise NomadAPIError(
            HTTPStatus.NOT_FOUND,
            f'No entry {entry_id} found in upload {upload_id}',
            step=step,
        )
    return entries[0]['mainfile']


async def read_raw_files(
    client: httpx.AsyncClient, upload_id: str, re_pattern: str
) -> dict[str, bytes]:
    """The upload's raw files whose path matches `re_pattern`, in one zip
    download; none when nothing matches. A missing upload is an error."""
    response = await client.get(
        f'/uploads/{upload_id}/raw/',
        params={'compress': 'true', 're_pattern': re_pattern},
        # a published upload's zip may be served from elsewhere
        follow_redirects=True,
    )
    check_response(response, step='read_raw_files')
    try:
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            return {
                info.filename: archive.read(info)
                for info in archive.infolist()
                if not info.is_dir()
            }
    except zipfile.BadZipFile as exc:
        raise NomadAPIError(
            0, f'Expected a zip of raw files: {exc}', step='read_raw_files'
        ) from exc


def _path(path: str) -> str:
    """A raw path in a URL: a lab's file name can hold '#', '?' or '%'."""
    return quote(path, safe='/')


# sand's own files: NOMAD stores them and parses nothing there, so a write
# or delete skips processing the upload (each run is seconds; #202)
UNPROCESSED_DIR = 'sheet_edit'


def _processing(directory: str) -> dict:
    """The query that keeps NOMAD from processing a write into `directory`."""
    own = directory == UNPROCESSED_DIR or directory.startswith(UNPROCESSED_DIR + '/')
    return {'trigger_processing': 'false'} if own else {}


@dataclass(frozen=True)
class RawFileWriter:
    """Raw-file writes that wait out NOMAD's upload processing.

    Every raw-file write runs a NOMAD workflow on the upload (and, outside
    `UNPROCESSED_DIR`, processes it), and NOMAD rejects further writes
    until it finishes. Poll the upload's process_running state and send the
    body only when the upload is idle — this avoids re-transmitting large
    files and does not depend on the wording of NOMAD's rejection message.
    """

    retry_interval_s: float = 1.0
    write_timeout_s: float = 60.0

    async def upload_raw_file(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        file_name: str,
        content: bytes,
        content_type: str,
    ) -> None:
        """PUT a raw file once the upload is idle."""
        # PUT raw only accepts a bare basename in file_name; the directory
        # goes into the URL path.
        directory, _, base_name = file_name.rpartition('/')
        await self._put_raw(
            client,
            upload_id,
            directory,
            file_name,
            params={'file_name': base_name, **_processing(directory)},
            content=content,
            headers={'Content-Type': content_type},
        )

    async def upload_raw_files(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        files: list[tuple[str, bytes, str]],
        directory: str = '',
    ) -> None:
        """PUT several raw files (name, content, content type) into one
        directory in one multipart request: one NOMAD run for all."""
        if any('/' in name for name, _, _ in files):
            raise ValueError('upload_raw_files takes names within `directory` only')
        await self._put_raw(
            client,
            upload_id,
            directory,
            ', '.join(name for name, _, _ in files),
            params=_processing(directory),
            files=[('file', (name, content, ctype)) for name, content, ctype in files],
        )

    async def _put_raw(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        directory: str,
        description: str,
        **request: object,
    ) -> None:
        """PUT once the upload is idle. A 400 caused by processing that
        started between the check and the PUT is retried."""
        deadline = time.monotonic() + self.write_timeout_s
        while True:
            await self.wait_until_writable(client, upload_id, deadline, description)
            response = await client.put(
                f'/uploads/{upload_id}/raw/{_path(directory)}', **request
            )
            if (
                response.status_code == HTTPStatus.BAD_REQUEST
                and time.monotonic() < deadline
                and await self._upload_is_processing(client, upload_id)
            ):
                continue
            check_response(response, step='upload_raw_file')
            return

    async def edit_upload_name(
        self, client: httpx.AsyncClient, upload_id: str, name: str
    ) -> None:
        """Set the upload's name once the upload is idle; like a PUT, a 400
        from processing that started in between is retried."""
        deadline = time.monotonic() + self.write_timeout_s
        while True:
            await self.wait_until_writable(client, upload_id, deadline, 'upload name')
            response = await client.post(
                f'/uploads/{upload_id}/edit', json={'metadata': {'upload_name': name}}
            )
            if (
                response.status_code == HTTPStatus.BAD_REQUEST
                and time.monotonic() < deadline
                and await self._upload_is_processing(client, upload_id)
            ):
                continue
            check_response(response, step='edit_upload_name')
            return

    async def wait_until_writable(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        deadline: float,
        file_name: str,
    ) -> None:
        """Wait until the upload exists, is unpublished, and is not
        processing; raise a NomadAPIError with the real cause otherwise."""
        while True:
            response = await client.get(f'/uploads/{upload_id}')
            if response.status_code == HTTPStatus.NOT_FOUND:
                raise NomadAPIError(
                    HTTPStatus.NOT_FOUND,
                    f'Upload {upload_id} does not exist',
                    step='upload_status',
                )
            check_response(response, step='upload_status')
            try:
                data = response.json().get('data') or {}
            except ValueError:
                data = {}
            if data.get('published'):
                raise NomadAPIError(
                    HTTPStatus.BAD_REQUEST,
                    f'Upload {upload_id} is published and read-only',
                    step='upload_status',
                )
            if not data.get('process_running'):
                return
            if time.monotonic() >= deadline:
                raise NomadAPIError(
                    HTTPStatus.BAD_REQUEST,
                    f'Upload {upload_id} still processing after '
                    f'{self.write_timeout_s:.0f}s; could not write {file_name}',
                    step='upload_raw_file',
                )
            await asyncio.sleep(self.retry_interval_s)

    async def read_raw_file(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        file_name: str,
        *,
        wait: bool = True,
    ) -> bytes | None:
        """The raw file's bytes once the upload is idle; None if absent.
        `wait=False` reads at once: for a file written long ago, which
        processing by other writes must not hold up."""
        if wait:
            await self.wait_until_writable(
                client, upload_id, time.monotonic() + self.write_timeout_s, file_name
            )
        response = await client.get(f'/uploads/{upload_id}/raw/{_path(file_name)}')
        if response.status_code == HTTPStatus.NOT_FOUND:
            return None
        check_response(response, step='read_raw_file')
        return response.content

    async def list_raw_dir(
        self, client: httpx.AsyncClient, upload_id: str, directory: str
    ) -> list[str]:
        """The names of the files in `directory` (not its directories);
        none when it does not exist."""
        response = await client.get(
            f'/uploads/{upload_id}/rawdir/{_path(directory)}',
            params={'page_size': 1000},
        )
        if response.status_code == HTTPStatus.NOT_FOUND:
            return []
        check_response(response, step='list_raw_dir')
        content = (response.json().get('directory_metadata') or {}).get('content', [])
        return [e['name'] for e in content if e.get('is_file')]

    async def delete_raw_file(
        self, client: httpx.AsyncClient, upload_id: str, file_name: str
    ) -> None:
        """DELETE a raw file once the upload is idle (already-gone is fine).
        Deleting triggers processing, like a PUT, with the same race."""
        deadline = time.monotonic() + self.write_timeout_s
        while True:
            await self.wait_until_writable(client, upload_id, deadline, file_name)
            response = await client.delete(
                f'/uploads/{upload_id}/raw/{_path(file_name)}',
                params=_processing(file_name.rpartition('/')[0]),
            )
            if response.status_code == HTTPStatus.NOT_FOUND:
                return
            if (
                response.status_code == HTTPStatus.BAD_REQUEST
                and time.monotonic() < deadline
                and await self._upload_is_processing(client, upload_id)
            ):
                continue
            check_response(response, step='delete_raw_file')
            return

    async def write_json(
        self, client: httpx.AsyncClient, upload_id: str, file_name: str, payload: dict
    ) -> None:
        await self.upload_raw_file(
            client,
            upload_id,
            file_name,
            json.dumps(payload, ensure_ascii=False).encode(),
            'application/json',
        )

    async def read_json(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        file_name: str,
        *,
        wait: bool = True,
    ) -> dict | None:
        """The raw file's JSON object; None if absent or not a JSON object.
        `wait` as in `read_raw_file`."""
        raw = await self.read_raw_file(client, upload_id, file_name, wait=wait)
        if raw is None:
            return None
        try:
            payload = json.loads(raw)
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None

    async def write_archive(
        self, client: httpx.AsyncClient, upload_id: str, mainfile: str, archive: dict
    ) -> None:
        """Serialize the archive dict and PUT it as the raw mainfile."""
        await self.upload_raw_file(
            client,
            upload_id,
            mainfile,
            json.dumps(archive).encode(),
            'application/json',
        )

    async def read_archive(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        mainfile: str,
        *,
        wait: bool = True,
    ) -> dict:
        """The raw mainfile's JSON, once the upload is idle.

        Raw files land in staging asynchronously after a PUT, so wait for
        processing to finish before reading - a plain GET right after a
        write can 404 even though the write succeeded. `wait=False` for a
        mainfile written long ago.
        """
        if wait:
            await self.wait_until_writable(
                client, upload_id, time.monotonic() + self.write_timeout_s, mainfile
            )
        response = await client.get(f'/uploads/{upload_id}/raw/{_path(mainfile)}')
        if response.status_code == HTTPStatus.NOT_FOUND:
            raise NomadAPIError(
                HTTPStatus.NOT_FOUND,
                f'No mainfile {mainfile} found in upload {upload_id}',
                step='read_archive',
            )
        check_response(response, step='read_archive')
        try:
            archive = response.json()
        except ValueError:
            raise NomadAPIError(
                0, f'Mainfile {mainfile} is not valid JSON', step='read_archive'
            )
        if not isinstance(archive, dict):
            raise NomadAPIError(
                0, f'Mainfile {mainfile} is not a JSON object', step='read_archive'
            )
        return archive

    async def _upload_is_processing(
        self, client: httpx.AsyncClient, upload_id: str
    ) -> bool:
        response = await client.get(f'/uploads/{upload_id}')
        if response.status_code != HTTPStatus.OK:
            return False
        try:
            data = response.json().get('data') or {}
        except ValueError:
            return False
        return bool(data.get('process_running'))
