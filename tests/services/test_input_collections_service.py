import json
from http import HTTPStatus

import httpx
import pytest
from nomad_http_fake import (
    SAND_COLLECTION_ID,
    UPLOAD_ID,
    FakeNomad,
    fake_with_collection,
    new_service,
    open_client,
)

from sand.services.input_collections import EXPERIMENT_MAINFILE
from sand.services.nomad_api import (
    NomadAPIError,
    NomadAuthError,
    entry_ref,
    upload_id_from_ref,
)


@pytest.mark.asyncio
async def test_create_writes_only_the_collection():
    fake = FakeNomad()

    async with open_client(fake) as client:
        await new_service().create_input_collection(client, 'scratch')

    collection = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert 'notes' not in collection
    assert list(fake.raw_files) == [EXPERIMENT_MAINFILE]


@pytest.mark.asyncio
async def test_list_input_collections_returns_summaries():
    fake = FakeNomad(
        query_results=[
            {
                'upload_id': UPLOAD_ID,
                'entry_id': 'e-1',
                'entry_name': 'perov_B1_a',
                'entry_create_time': '2026-11-02T09:30:00+00:00',
            },
            {'upload_id': UPLOAD_ID, 'entry_id': 'e-0'},
        ]
    )

    async with open_client(fake) as client:
        experiments = await new_service().list_input_collections(client)

    assert [e.entry_id for e in experiments] == ['e-1', 'e-0']
    assert experiments[0].upload_id == UPLOAD_ID
    assert experiments[0].entry_id == 'e-1'
    assert experiments[0].name == 'perov_B1_a'
    assert experiments[0].created == '2026-11-02T09:30:00+00:00'
    # an entry without a name or time (an old one) still lists
    assert (experiments[1].name, experiments[1].created) == ('', None)


@pytest.mark.asyncio
async def test_a_read_without_wait_ignores_processing():
    # a download of a file written long ago must not wait out processing
    # that other writes set off: no status poll, the bytes at once
    polls_left = 10
    fake = FakeNomad(processing_polls=polls_left)
    fake.raw_files['sheet_edit/uploaded.xlsx.origin'] = b'xlsx'
    fake.raw_files[EXPERIMENT_MAINFILE] = json.dumps(
        {'data': {'name': 'batch 7', 'description': 'batch 7.xlsx'}}
    ).encode()

    async with open_client(fake) as client:
        service = new_service()
        sheet = await service.writer.read_raw_file(
            client, UPLOAD_ID, 'sheet_edit/uploaded.xlsx.origin', wait=False
        )
        description = await service.input_collection_description(
            client, UPLOAD_ID, SAND_COLLECTION_ID, wait=False
        )

    assert sheet == b'xlsx'
    assert description == 'batch 7.xlsx'
    assert fake.processing_polls == polls_left  # never asked


@pytest.mark.asyncio
async def test_write_retries_when_processing_starts_after_the_idle_check():
    # the check-then-PUT race: NOMAD rejects the PUT although the upload
    # looked idle; the service re-checks the status and retries
    fake = FakeNomad(blocked_writes=1)

    async with open_client(fake) as client:
        await new_service().create_input_collection(client, 'x')

    assert EXPERIMENT_MAINFILE in fake.raw_files


@pytest.mark.asyncio
async def test_invalid_token_raises_auth_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={'detail': 'unauthorized'})

    async with open_client(handler) as client:
        with pytest.raises(NomadAuthError):
            await new_service().create_input_collection(client, 'x')


def test_build_client_sends_bearer_token():
    client = new_service().build_client('tok-1')
    assert client.headers['Authorization'] == 'Bearer tok-1'


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [HTTPStatus.OK, HTTPStatus.NOT_FOUND])
async def test_delete_input_collection_deletes_the_upload(status):
    requests = []

    def handler(request):
        requests.append((request.method, request.url.path))
        return httpx.Response(status)

    async with open_client(handler) as client:
        await new_service().delete_input_collection(client, 'up1')

    assert requests == [('DELETE', '/nomad-oasis/api/v1/uploads/up1')]


@pytest.mark.asyncio
async def test_delete_input_collection_reports_a_refusal():
    def handler(request):
        return httpx.Response(HTTPStatus.BAD_REQUEST, json={'detail': 'processing'})

    async with open_client(handler) as client:
        with pytest.raises(NomadAPIError) as info:
            await new_service().delete_input_collection(client, 'up1')

    assert info.value.step == 'delete_upload'


@pytest.mark.asyncio
async def test_rename_writes_the_entry_and_the_upload_name():
    fake = fake_with_collection('batch 7')

    async with open_client(fake) as client:
        renamed = await new_service().rename_input_collection(
            client, UPLOAD_ID, SAND_COLLECTION_ID, '  batch   8 '
        )

    assert (renamed.upload_id, renamed.entry_id, renamed.name) == (
        UPLOAD_ID,
        SAND_COLLECTION_ID,
        'batch 8',
    )
    assert fake.upload_name == 'batch 8'
    data = fake.archive(EXPERIMENT_MAINFILE)['data']
    assert data['name'] == 'batch 8'
    # the rest of the collection is left as it was
    assert data['description'] == 'batch.xlsx'
    assert data['notes'] == []


@pytest.mark.asyncio
async def test_rename_waits_out_processing_and_a_blocked_edit():
    fake = fake_with_collection('batch 7')
    fake.processing_polls = 2  # a job is writing when the rename comes
    fake.blocked_edits = 1  # and another write slips in before the edit

    async with open_client(fake) as client:
        renamed = await new_service().rename_input_collection(
            client, UPLOAD_ID, SAND_COLLECTION_ID, 'batch 8'
        )

    assert renamed.name == 'batch 8'
    assert fake.upload_name == 'batch 8'
    assert fake.put_attempts == 1
    assert fake.archive(EXPERIMENT_MAINFILE)['data']['name'] == 'batch 8'


@pytest.mark.asyncio
async def test_rename_leaves_the_entry_when_the_upload_refuses():
    fake = fake_with_collection('batch 7')
    fake.edit_refused = True

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await new_service().rename_input_collection(
                client, UPLOAD_ID, SAND_COLLECTION_ID, 'batch 8'
            )

    # refused at once: no processing to wait out, no retry till the timeout
    assert excinfo.value.status_code == HTTPStatus.BAD_REQUEST
    assert fake.put_attempts == 0
    assert fake.archive(EXPERIMENT_MAINFILE)['data']['name'] == 'batch 7'


@pytest.mark.asyncio
async def test_rename_refuses_a_blank_name_without_asking_nomad():
    fake = fake_with_collection('batch 7')

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as excinfo:
            await new_service().rename_input_collection(
                client, UPLOAD_ID, SAND_COLLECTION_ID, '  \n '
            )

    assert excinfo.value.status_code == HTTPStatus.BAD_REQUEST
    assert fake.upload_name is None
    assert fake.put_attempts == 0


def test_the_upload_of_a_reference():
    assert upload_id_from_ref(entry_ref('up-1', 'e-1')) == 'up-1'
    with pytest.raises(NomadAPIError):
        upload_id_from_ref('e-1')
