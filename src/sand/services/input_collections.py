import asyncio
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus

import httpx
from nomad.utils import generate_entry_id

from sand.services.nomad_api import (
    NomadAPIError,
    RawFileWriter,
    build_client,
    check_response,
    create_upload,
    delete_upload,
    entry_mainfile,
    gui_entry_url,
    gui_upload_url,
)

INPUT_COLLECTION_M_DEF = (
    'nomad_voice_eln.schema_packages.schema_package.InputCollection'
)
# Mainfile of the InputCollection entry in an experiment upload created by sand.
EXPERIMENT_MAINFILE = 'experiment.archive.json'


@dataclass
class EntryHandle:
    upload_id: str
    entry_id: str


@dataclass
class InputCollectionSummary:
    upload_id: str
    entry_id: str
    name: str
    created: str | None = None  # entry_create_time, ISO 8601


class InputCollectionsService:
    """The input collections: one is a NOMAD upload holding an InputCollection
    entry (EXPERIMENT_MAINFILE), which links its recordings and notes
    (`services/inputs.py`) and the sheet once sent (`services/sending.py`).
    Those work on the upload through this service."""

    def __init__(
        self,
        base_url: str,
        retry_interval_s: float = 1.0,
        write_timeout_s: float = 60.0,
    ) -> None:
        self._base_url = base_url
        self.writer = RawFileWriter(retry_interval_s, write_timeout_s)
        # Adding and deleting an input, and sending, rewrite the collection
        # archive whole; concurrent ones would drop each other's change.
        # Per-process only: enough for one app worker.
        self._collection_locks: dict[tuple[str, str], asyncio.Lock] = {}

    def build_client(self, token: str) -> httpx.AsyncClient:
        return build_client(self._base_url, token)

    def entry_url(self, upload_id: str, entry_id: str) -> str:
        return gui_entry_url(self._base_url, upload_id, entry_id)

    def upload_url(self, upload_id: str) -> str:
        return gui_upload_url(self._base_url, upload_id)

    async def list_input_collections(
        self, client: httpx.AsyncClient
    ) -> list[InputCollectionSummary]:
        """The user's unpublished InputCollection entries (published ones
        are read-only)."""
        entries: list[dict] = []
        page_after_value = None
        while True:
            pagination = {
                'page_size': 100,
                'order_by': 'entry_create_time',
                'order': 'desc',
            }
            if page_after_value:
                pagination['page_after_value'] = page_after_value
            response = await client.post(
                '/entries/query',
                json={
                    'owner': 'user',
                    'query': {
                        'section_defs.definition_qualified_name': (
                            INPUT_COLLECTION_M_DEF
                        ),
                        'published': False,
                    },
                    'required': {
                        'include': [
                            'entry_id',
                            'upload_id',
                            'entry_name',
                            'entry_create_time',
                        ]
                    },
                    'pagination': pagination,
                },
            )
            check_response(response, step='list_input_collections')
            body = response.json()
            page = body.get('data', [])
            entries.extend(page)
            page_after_value = body.get('pagination', {}).get('next_page_after_value')
            if not page_after_value or not page:
                break
        return [
            InputCollectionSummary(
                upload_id=entry['upload_id'],
                entry_id=entry['entry_id'],
                name=entry.get('entry_name') or '',
                created=entry.get('entry_create_time'),
            )
            for entry in entries
        ]

    async def delete_input_collection(
        self, client: httpx.AsyncClient, upload_id: str
    ) -> None:
        """The whole upload: a collection is one upload."""
        await delete_upload(client, upload_id)

    async def create_input_collection(
        self, client: httpx.AsyncClient, name: str, description: str = ''
    ) -> EntryHandle:
        """`description` is the schema's one free field: a sheet collection
        keeps the uploaded file's name there."""
        upload_id = await create_upload(client, upload_name=name)
        data = {
            'm_def': INPUT_COLLECTION_M_DEF,
            'name': name,
            'datetime': utc_now_iso(),
        }
        if description:
            data['description'] = description
        await self.writer.write_archive(
            client, upload_id, EXPERIMENT_MAINFILE, {'data': data}
        )
        return EntryHandle(
            upload_id=upload_id,
            entry_id=generate_entry_id(upload_id, EXPERIMENT_MAINFILE),
        )

    async def rename_input_collection(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
        name: str,
    ) -> InputCollectionSummary:
        """The collection's `name` (what the list shows) and the upload's.

        The upload's name goes first: should the entry's write fail, the
        page still shows the name it has. The entry write waits out the
        reprocessing, so a list read right after sees the new name.
        """
        name = ' '.join(name.split())
        if not name:
            raise NomadAPIError(
                HTTPStatus.BAD_REQUEST, 'a name is needed', step='rename'
            )
        mainfile = await self.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        async with self.collection_lock(upload_id, mainfile):
            await self.writer.edit_upload_name(client, upload_id, name)
            archive = await self.writer.read_archive(
                client, upload_id, mainfile, wait=False
            )
            data = archive.get('data')
            if not isinstance(data, dict):
                raise NomadAPIError(
                    HTTPStatus.NOT_FOUND,
                    f'entry {collection_entry_id} has no data to name',
                    step='rename',
                )
            data['name'] = name
            archive['data'] = data
            await self.write_and_wait(client, upload_id, mainfile, archive)
        # no `created`: the page keeps the list's, and a query after two
        # successful writes would only be one more thing to fail
        return InputCollectionSummary(
            upload_id=upload_id, entry_id=collection_entry_id, name=name
        )

    def collection_lock(self, upload_id: str, mainfile: str) -> asyncio.Lock:
        """Taken after an input's lock (`InputsService`), never before one."""
        return self._collection_locks.setdefault((upload_id, mainfile), asyncio.Lock())

    async def write_and_wait(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        mainfile: str,
        archive: dict,
    ) -> None:
        """Write an input (or the collection) and wait for NOMAD to
        reprocess it, so a list read right after already sees the change."""
        await self.writer.write_archive(client, upload_id, mainfile, archive)
        await self.writer.wait_until_writable(
            client,
            upload_id,
            time.monotonic() + self.writer.write_timeout_s,
            mainfile,
        )

    async def input_collection_name(
        self, client: httpx.AsyncClient, upload_id: str, collection_entry_id: str
    ) -> str:
        name = await self._collection_field(
            client, upload_id, collection_entry_id, 'name'
        )
        return name or 'experiment'

    async def input_collection_description(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
        *,
        wait: bool = True,
    ) -> str:
        """`wait=False`: read at once, without waiting out processing that
        other writes to the upload set off (a download must not)."""
        return await self._collection_field(
            client, upload_id, collection_entry_id, 'description', wait=wait
        )

    async def _collection_field(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
        field: str,
        *,
        wait: bool = True,
    ) -> str:
        mainfile = await self.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        archive = await self.writer.read_archive(client, upload_id, mainfile, wait=wait)
        data = archive.get('data')
        value = data.get(field) if isinstance(data, dict) else None
        return str(value).strip() if value else ''

    async def resolve_collection_mainfile(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
    ) -> str:
        """return mainfile path"""
        if collection_entry_id == generate_entry_id(upload_id, EXPERIMENT_MAINFILE):
            return EXPERIMENT_MAINFILE
        return await entry_mainfile(
            client, upload_id, collection_entry_id, step='find_collection'
        )


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
