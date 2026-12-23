"""A fake NOMAD for the endpoint tests: the three services over an
in-memory raw-file store, and the app around the router."""

import contextlib
import json
from dataclasses import dataclass, field

import httpx
from fastapi import FastAPI

from sand.apis.routers.input_collections import router
from sand.services.input_collections import EntryHandle, InputCollectionSummary
from sand.services.inputs import CollectedInput
from sand.services.nomad_api import NomadAPIError
from sand.services.sending import SentBatch

UPLOAD = 'upload-1'
COLLECTION = 'collection-1'
USER = 'user-1'
USERNAME = 'tester'
TOKEN = 'tok'


def nomad_down(step: str) -> NomadAPIError:
    return NomadAPIError(503, 'NOMAD is down', step=step)


def nomad(me: dict):
    """What the endpoints ask NOMAD directly, beside the services."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == '/users/me'
        return httpx.Response(200, json=me)

    return handler


@dataclass
class FakeWriter:
    files: dict[str, bytes] = field(default_factory=dict)
    types: dict[str, str] = field(default_factory=dict)
    failing: bool = False  # every write raises
    failure: Exception | None = None  # what a write raises instead of NOMAD's error
    writes_allowed: int | None = None  # None: all; else writes before NOMAD is down

    reads: list[tuple[str, bool]] = field(default_factory=list)  # (name, waited)
    # other uploads' files, by upload id: the sheet sent to NOMAD
    elsewhere: dict[str, dict[str, bytes]] = field(default_factory=dict)
    reads_elsewhere: list[tuple[str, str, bool]] = field(default_factory=list)

    async def read_raw_file(self, client, upload_id, name, *, wait=True):
        if upload_id != UPLOAD:
            self.reads_elsewhere.append((upload_id, name, wait))
            return self.elsewhere.get(upload_id, {}).get(name)
        self.reads.append((name, wait))
        return self.files.get(name)

    async def read_json(self, client, upload_id, name, *, wait=True):
        # like the real writer: through read_raw_file, so `reads` sees it;
        # None when absent or not a JSON object
        raw = await self.read_raw_file(client, upload_id, name, wait=wait)
        if raw is None:
            return None
        try:
            payload = json.loads(raw)
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None

    async def upload_raw_file(self, client, upload_id, name, content, content_type):
        assert upload_id == UPLOAD
        if self.failure is not None:
            raise self.failure
        if self.failing or self.writes_allowed == 0:
            raise nomad_down('upload_raw_file')
        if self.writes_allowed is not None:
            self.writes_allowed -= 1
        self.files[name] = content
        self.types[name] = content_type

    async def upload_raw_files(self, client, upload_id, files, directory=''):
        # one request: all of them or none
        assert upload_id == UPLOAD
        if self.failure is not None:
            raise self.failure
        if self.failing or self.writes_allowed == 0:
            raise nomad_down('upload_raw_files')
        if self.writes_allowed is not None:
            self.writes_allowed -= 1
        for name, content, content_type in files:
            path = f'{directory}/{name}' if directory else name
            self.files[path] = content
            self.types[path] = content_type

    async def delete_raw_file(self, client, upload_id, name):
        assert upload_id == UPLOAD
        if self.failing or self.writes_allowed == 0:
            raise nomad_down('delete_raw_file')
        if self.writes_allowed is not None:
            self.writes_allowed -= 1
        self.files.pop(name, None)

    async def list_raw_dir(self, client, upload_id, directory):
        return [
            name.rpartition('/')[2]
            for name in self.files
            if name.rpartition('/')[0] == directory
        ]

    async def write_json(self, client, upload_id, name, payload):
        await self.upload_raw_file(
            client, upload_id, name, json.dumps(payload).encode(), 'application/json'
        )


@dataclass
class FakeServices:
    writer: FakeWriter = field(default_factory=FakeWriter)
    inputs: list[CollectedInput] = field(default_factory=list)
    name: str = 'batch 7'
    description: str = 'batch.xlsx'
    collections: list[InputCollectionSummary] = field(default_factory=list)
    me: dict = field(default_factory=lambda: {'user_id': USER, 'username': USERNAME})
    created: list[str] = field(default_factory=list)
    descriptions: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    revised: list[tuple[str, str]] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    recordings: list = field(default_factory=list)  # AudioUpload
    notes: list[tuple[str, str, str]] = field(default_factory=list)  # text, by, label
    renamed: list[str] = field(default_factory=list)
    undeletable: bool = False
    unrenamable: bool = False
    sent: SentBatch | None = None  # where the sheet was sent
    sends: list[tuple[str, bytes]] = field(default_factory=list)  # (file name, sheet)
    batches: list = field(default_factory=list)  # BatchSummary, in NOMAD
    in_nomad: set[str] = field(default_factory=set)  # Nomad IDs NOMAD has already
    asked_ids: list[str] = field(default_factory=list)
    left_ids: set[str] = field(default_factory=set)  # those of an upload a send left
    sent_waits: list[bool] = field(default_factory=list)  # each sent_sheet's `wait`
    sent_list: dict = field(default_factory=dict)  # entry id -> SentBatch

    def build_client(self, token):
        assert token == TOKEN
        return contextlib.nullcontext(
            httpx.AsyncClient(
                transport=httpx.MockTransport(nomad(self.me)), base_url='http://n'
            )
        )

    def entry_url(self, upload_id, entry_id):
        return f'http://nomad/{upload_id}/{entry_id}'

    def upload_url(self, upload_id):
        return f'http://nomad/{upload_id}'

    async def send_sheet(
        self, client, upload_id, collection_entry_id, file_name, sheet
    ):
        assert (upload_id, collection_entry_id) == (UPLOAD, COLLECTION)
        self.sends.append((file_name, sheet))
        self.sent = SentBatch(
            'data-upload', 'sheet-entry', file_name.removesuffix('.xlsx')
        )
        self.writer.elsewhere['data-upload'] = {file_name: sheet}
        return self.sent

    async def take_back_left(self, client, upload_id, collection_entry_id):
        # the samples of an upload a failed send left are in NOMAD no more
        self.in_nomad -= self.left_ids
        return {}

    async def lab_ids_in_use(self, client, lab_ids):
        self.asked_ids = list(lab_ids)
        return [i for i in lab_ids if i in self.in_nomad]

    async def sent_sheet(self, client, upload_id, collection_entry_id, wait=False):
        self.sent_waits.append(wait)
        assert (upload_id, collection_entry_id) == (UPLOAD, COLLECTION)
        return self.sent

    async def sent_sheets(self, client):
        return self.sent_list

    async def list_batches(self, client):
        return self.batches

    async def list_input_collections(self, client):
        return self.collections

    async def create_input_collection(self, client, name, description=''):
        self.created.append(name)
        self.descriptions.append(description)
        return EntryHandle(upload_id=UPLOAD, entry_id=COLLECTION)

    async def delete_input_collection(self, client, upload_id):
        if self.undeletable:
            raise nomad_down('delete_upload')
        self.deleted.append(upload_id)

    async def collect_inputs(self, client, upload_id, collection_entry_id):
        assert (upload_id, collection_entry_id) == (UPLOAD, COLLECTION)
        return self.inputs

    async def revise_input(  # noqa: PLR0913
        self, client, upload_id, entry_id, text, collection_entry_id, *, by
    ):
        assert by == self.me['user_id']
        self.revised.append((entry_id, text))
        return 'note'

    async def add_audio(self, client, upload_id, upload, collection_entry_id):
        self.recordings.append(upload)
        return EntryHandle(upload_id=UPLOAD, entry_id='a1')

    async def add_written_note(  # noqa: PLR0913
        self, client, upload_id, text, collection_entry_id, *, by, label=''
    ):
        self.notes.append((text, by, label))
        return EntryHandle(upload_id=UPLOAD, entry_id='n9')

    async def delete_input(self, client, upload_id, entry_id, collection_entry_id):
        self.removed.append(entry_id)

    async def rename_input_collection(
        self, client, upload_id, collection_entry_id, name
    ):
        assert (upload_id, collection_entry_id) == (UPLOAD, COLLECTION)
        if self.unrenamable:
            raise nomad_down('edit_upload_name')
        self.renamed.append(name)
        self.name = name
        # like the service: no `created`
        return InputCollectionSummary(upload_id=UPLOAD, entry_id=COLLECTION, name=name)

    async def input_collection_name(self, client, upload_id, collection_entry_id):
        assert (upload_id, collection_entry_id) == (UPLOAD, COLLECTION)
        return self.name

    async def input_collection_description(
        self, client, upload_id, collection_entry_id, *, wait=True
    ):
        assert (upload_id, collection_entry_id) == (UPLOAD, COLLECTION)
        return self.description


def note(entry_id: str, text: str | None) -> CollectedInput:
    return CollectedInput(
        entry_id=entry_id, kind='note', text=text, label='', datetime=None
    )


def api(services: FakeServices, token: str | None = TOKEN) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(router, prefix='/api')
    app.state.collections = services
    # the one fake plays all three services
    app.state.inputs = services
    app.state.sending = services
    headers = {} if token is None else {'Authorization': f'Bearer {token}'}
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url='http://sand', headers=headers
    )
