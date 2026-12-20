"""Sending the sheet to an upload of its own, and what NOMAD has there."""

import json
from http import HTTPStatus

import httpx
import pytest
from nomad.utils import generate_entry_id
from nomad_http_fake import (
    SAND_COLLECTION_ID,
    UPLOAD_ID,
    FakeNomad,
    fake_with_collection,
    new_service,
    open_client,
)

from sand.services.input_collections import EXPERIMENT_MAINFILE
from sand.services.nomad_api import NomadAPIError, entry_ref
from sand.services.sending import SENDING_FILE, SendingService


def sending() -> SendingService:
    return SendingService(new_service())


DATA_UPLOAD_ID = 'up-data'
LEFT_UPLOAD_ID = 'up-left'  # of an earlier send that did not finish
SHEET_NAME = 'KIT_Synth_20250101_B1_0.xlsx'


class _FakeNomadWithData:
    """`FakeNomad` for the sheet's own upload, plus the data upload a
    send creates."""

    def __init__(
        self,
        fake: FakeNomad,
        put_fails: bool | str = False,  # 'no answer': a transport error
        link: str = 'works',
        delete_fails: bool = False,
    ):
        self.fake = fake
        self.put_fails = put_fails
        # 'works'; 'fails': the collection's write is refused; 'lands':
        # written, but NOMAD answers an error all the same; 'unknown':
        # refused, and the collection can't be read after
        self.link = link
        self.link_failed = False
        self.delete_fails = delete_fails
        self.created_name: str | None = None
        self.data_files: dict[str, bytes] = {}
        self.data_params: dict[str, str] = {}
        self.deleted: list[str] = []
        self.gone: set[str] = set()  # data uploads deleted in NOMAD

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == 'POST' and path.endswith('/uploads'):
            self.created_name = request.url.params.get('upload_name')
            return httpx.Response(200, json={'upload_id': DATA_UPLOAD_ID})
        for data_upload_id in (DATA_UPLOAD_ID, LEFT_UPLOAD_ID):
            if f'/uploads/{data_upload_id}' in path:
                return self._data_upload(request, data_upload_id)
        return self._work_upload(request)

    def _work_upload(self, request: httpx.Request) -> httpx.Response:
        if self.link_failed and self.link == 'unknown' and '/raw/' in request.url.path:
            return httpx.Response(502, json={'detail': 'gateway timeout'})
        links = request.url.params.get('file_name') == EXPERIMENT_MAINFILE
        if request.method == 'PUT' and links and self.link != 'works':
            if self.link == 'lands':
                self.fake(request)
            self.link_failed = True
            return httpx.Response(502, json={'detail': 'gateway timeout'})
        return self.fake(request)

    def _data_upload(self, request: httpx.Request, upload_id: str) -> httpx.Response:
        if upload_id in self.gone:
            return httpx.Response(404, json={'detail': 'upload not found'})
        if request.method == 'DELETE':
            if self.delete_fails:
                return httpx.Response(400, json={'detail': 'still processing'})
            self.deleted.append(upload_id)
            return httpx.Response(200, json={})
        if request.method == 'PUT':
            if self.put_fails == 'no answer':
                raise httpx.ReadTimeout('no answer', request=request)
            if self.put_fails:
                return httpx.Response(500, json={'detail': 'disk full'})
            self.data_params = dict(request.url.params)
            self.data_files[request.url.params['file_name']] = request.content
            return httpx.Response(200, json={})
        return httpx.Response(
            200,
            json={
                'data': {
                    'process_running': False,
                    'published': False,
                    'upload_name': self.created_name,
                }
            },
        )


@pytest.mark.asyncio
async def test_send_puts_the_sheet_into_a_new_upload_and_links_it():
    fake = _FakeNomadWithData(fake_with_collection('batch 7'))

    async with open_client(fake) as client:
        sent = await sending().send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )

    assert fake.created_name == 'KIT_Synth_20250101_B1_0'
    assert fake.data_files == {SHEET_NAME: b'XLSX'}
    # at the upload's top, processed: the parser is to read it
    assert 'trigger_processing' not in fake.data_params
    assert (sent.upload_id, sent.entry_id) == (
        DATA_UPLOAD_ID,
        generate_entry_id(DATA_UPLOAD_ID, SHEET_NAME),
    )
    data = fake.fake.archive(EXPERIMENT_MAINFILE)['data']
    assert data['derived_entries'] == [entry_ref(DATA_UPLOAD_ID, sent.entry_id)]
    assert data['name'] == 'batch 7'  # the rest left as it was


@pytest.mark.asyncio
async def test_a_failed_send_takes_the_new_upload_back():
    fake = _FakeNomadWithData(fake_with_collection('batch 7'), put_fails=True)

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError):
            await sending().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert fake.deleted == [DATA_UPLOAD_ID]
    assert 'derived_entries' not in fake.fake.archive(EXPERIMENT_MAINFILE)['data']


@pytest.mark.asyncio
async def test_where_a_sheet_was_sent():
    fake = _FakeNomadWithData(fake_with_collection('batch 7'))

    async with open_client(fake) as client:
        sent_by = sending()
        assert await sent_by.sent_sheet(client, UPLOAD_ID, SAND_COLLECTION_ID) is None
        await sent_by.send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )
        sent = await sent_by.sent_sheet(client, UPLOAD_ID, SAND_COLLECTION_ID)

    assert (sent.upload_id, sent.entry_id) == (
        DATA_UPLOAD_ID,
        generate_entry_id(DATA_UPLOAD_ID, SHEET_NAME),
    )
    assert sent.name == 'KIT_Synth_20250101_B1_0'  # the upload's: the batch


@pytest.mark.asyncio
async def test_a_sheet_whose_batch_upload_was_deleted_is_not_sent():
    # deleted in NOMAD, e.g. after its parser failed: the sheet can go again
    fake = _FakeNomadWithData(fake_with_collection('batch 7'))

    async with open_client(fake) as client:
        sent_by = sending()
        await sent_by.send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )
        fake.gone.add(DATA_UPLOAD_ID)
        assert await sent_by.sent_sheet(client, UPLOAD_ID, SAND_COLLECTION_ID) is None


@pytest.mark.asyncio
async def test_a_failed_link_takes_the_new_upload_back():
    # left there, a second send would put the same samples into NOMAD twice
    fake = _FakeNomadWithData(fake_with_collection('batch 7'), link='fails')

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as info:
            await sending().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert fake.deleted == [DATA_UPLOAD_ID]
    assert 'nothing was sent' in info.value.detail


@pytest.mark.asyncio
async def test_a_link_that_landed_despite_an_error_is_sent():
    fake = _FakeNomadWithData(fake_with_collection('batch 7'), link='lands')

    async with open_client(fake) as client:
        sent = await sending().send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )

    assert sent.upload_id == DATA_UPLOAD_ID
    assert fake.deleted == []


@pytest.mark.asyncio
async def test_an_upload_that_may_be_linked_stays():
    # deleting it would leave this sheet linking to nothing
    fake = _FakeNomadWithData(fake_with_collection('batch 7'), link='unknown')

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as info:
            await sending().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert fake.deleted == []
    assert f'in upload {DATA_UPLOAD_ID}, maybe not linked' in info.value.detail


@pytest.mark.asyncio
async def test_an_upload_that_cannot_be_taken_back_is_named():
    fake = _FakeNomadWithData(
        fake_with_collection('batch 7'), put_fails=True, delete_fails=True
    )

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as info:
            await sending().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert f'upload {DATA_UPLOAD_ID} may hold the Excel' in info.value.detail


@pytest.mark.asyncio
async def test_the_nomad_ids_nomad_has_already():
    queries = []

    def handler(request):
        queries.append(json.loads(request.content))
        # a sample of another upload, and an entry with other lab ids
        lab_ids = ['KIT_S_0_2', 'KIT_']
        return httpx.Response(
            200, json={'data': [{'results': {'eln': {'lab_ids': lab_ids}}}]}
        )

    async with open_client(handler) as client:
        used = await sending().lab_ids_in_use(client, ['KIT_S_0_1', 'KIT_S_0_2'])

    assert used == ['KIT_S_0_2']
    # as the parsers look samples up: others' published ones too
    assert queries[0]['owner'] == 'all'
    assert queries[0]['query'] == {
        'results.eln.lab_ids:any': ['KIT_S_0_1', 'KIT_S_0_2']
    }


@pytest.mark.asyncio
async def test_the_nomad_ids_are_looked_up_page_by_page():
    pages = {
        None: (
            {
                'data': [{'results': {'eln': {'lab_ids': ['KIT_S_0_1']}}}],
                'pagination': {'next_page_after_value': 'p2'},
            }
        ),
        'p2': {
            'data': [{'results': {'eln': {'lab_ids': ['KIT_S_0_3']}}}],
            'pagination': {},
        },
    }

    def handler(request):
        after = json.loads(request.content)['pagination'].get('page_after_value')
        return httpx.Response(200, json=pages[after])

    async with open_client(handler) as client:
        used = await sending().lab_ids_in_use(
            client, ['KIT_S_0_1', 'KIT_S_0_2', 'KIT_S_0_3']
        )

    assert used == ['KIT_S_0_1', 'KIT_S_0_3']


def _left_by_a_send(fake: _FakeNomadWithData) -> None:
    fake.fake.raw_files[SENDING_FILE] = json.dumps(
        {SAND_COLLECTION_ID: LEFT_UPLOAD_ID}
    ).encode()


@pytest.mark.asyncio
async def test_a_send_records_its_upload_before_the_sheet_goes():
    fake = _FakeNomadWithData(fake_with_collection('batch 7'), put_fails=True)

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError):
            await sending().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert json.loads(fake.fake.raw_files[SENDING_FILE]) == {
        SAND_COLLECTION_ID: DATA_UPLOAD_ID
    }


@pytest.mark.asyncio
async def test_the_upload_an_earlier_send_left_goes_first():
    # its link and the check of it both failed: the same samples twice else
    fake = _FakeNomadWithData(fake_with_collection('batch 7'))
    _left_by_a_send(fake)

    async with open_client(fake) as client:
        sent = await sending().send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )

    assert fake.deleted == [LEFT_UPLOAD_ID]
    assert sent.upload_id == DATA_UPLOAD_ID
    assert json.loads(fake.fake.raw_files[SENDING_FILE]) == {
        SAND_COLLECTION_ID: DATA_UPLOAD_ID
    }


@pytest.mark.asyncio
async def test_nothing_is_sent_while_an_earlier_upload_stays():
    fake = _FakeNomadWithData(fake_with_collection('batch 7'), delete_fails=True)
    _left_by_a_send(fake)

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as info:
            await sending().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert info.value.status_code == HTTPStatus.CONFLICT
    assert f'left upload {LEFT_UPLOAD_ID}' in info.value.detail
    assert fake.created_name is None
    assert fake.data_files == {}


@pytest.mark.asyncio
async def test_an_earlier_upload_deleted_in_nomad_is_no_obstacle():
    fake = _FakeNomadWithData(fake_with_collection('batch 7'))
    _left_by_a_send(fake)
    fake.gone.add(LEFT_UPLOAD_ID)

    async with open_client(fake) as client:
        sent = await sending().send_sheet(
            client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
        )

    assert sent.upload_id == DATA_UPLOAD_ID
    assert fake.deleted == []


@pytest.mark.asyncio
async def test_a_send_without_an_answer_is_a_nomad_error():
    # not an httpx error: the endpoint answers 502, not 500
    fake = _FakeNomadWithData(fake_with_collection('batch 7'), put_fails='no answer')

    async with open_client(fake) as client:
        with pytest.raises(NomadAPIError) as info:
            await sending().send_sheet(
                client, UPLOAD_ID, SAND_COLLECTION_ID, SHEET_NAME, b'XLSX'
            )

    assert fake.deleted == [DATA_UPLOAD_ID]
    assert 'nothing was sent' in info.value.detail


def _batches_nomad(pages: list[list[dict]], counts: dict[str, int], queries: list):
    """NOMAD with the batch sheets in pages, and samples per upload."""

    def handler(request):
        query = json.loads(request.content)
        queries.append(query)
        if 'aggregations' in query:
            buckets = [{'value': u, 'count': n} for u, n in counts.items()]
            return httpx.Response(
                200, json={'aggregations': {'per_upload': {'terms': {'data': buckets}}}}
            )
        at = int(query['pagination'].get('page_after_value') or 0)
        more = {'next_page_after_value': str(at + 1)} if at + 1 < len(pages) else {}
        return httpx.Response(200, json={'data': pages[at], 'pagination': more})

    return handler


def _sheet(entry_id, upload_id, mainfile, status='SUCCESS', **more):
    return {
        'entry_id': entry_id,
        'upload_id': upload_id,
        'mainfile': mainfile,
        'process_status': status,
        'processed': status == 'SUCCESS',
        **more,
    }


@pytest.mark.asyncio
async def test_the_batches_are_the_sheets_the_lab_parser_read():
    queries = []
    pages = [
        [
            _sheet(
                'e-a',
                'up-a',
                'KIT_S_20260914_B1_0.xlsx',
                entry_create_time='2026-09-14T10:00:00',
                upload_name='Stability series',
            ),
            _sheet('e-b', 'up-b', 'sheets/B2_0.xlsx', published=True),
        ],
        # on a second page: read when NOMAD could not, and one being read
        [
            _sheet('e-c', 'up-c', 'C.xlsx', status='FAILURE'),
            _sheet('e-d', 'up-d', 'D.xlsx', status='RUNNING'),
            # how NOMAD indexes an entry its parser failed on
            _sheet('e-e', 'up-e', 'E.xlsx', status=None),
        ],
    ]
    handler = _batches_nomad(pages, {'up-a': 43, 'up-b': 40}, queries)

    async with open_client(handler) as client:
        batches = await sending().list_batches(client)

    assert [(b.name, b.published, b.samples, b.state) for b in batches] == [
        ('KIT_S_20260914_B1_0', False, 43, 'read'),
        ('B2_0', True, 40, 'read'),
        ('C', False, 0, 'failed'),
        ('D', False, 0, 'reading'),
        ('E', False, 0, 'failed'),
    ]
    assert batches[0].created == '2026-09-14T10:00:00'
    assert [b.project for b in batches[:2]] == ['Stability series', '']
    # the user's own, published ones too
    assert queries[0]['owner'] == 'user'
    assert queries[0]['query'] == {
        'parser_name': 'nomad_perotf.parsers:perotf_experiment_parser'
    }
    assert queries[1]['pagination']['page_after_value'] == '1'
    count = queries[2]
    assert count['query'] == {
        'section_defs.definition_qualified_name': (
            'nomad_perotf.schema_packages.perotf_package.peroTF_Sample'
        ),
        'upload_id:any': ['up-a', 'up-b', 'up-c', 'up-d', 'up-e'],
    }
    assert count['aggregations']['per_upload']['terms'] == {
        'quantity': 'upload_id',
        'size': 5,
    }


@pytest.mark.asyncio
async def test_two_sheets_in_an_upload_have_no_sample_count():
    # whose the upload's samples are is not known
    pages = [[_sheet('e-1', 'up', 'A.xlsx'), _sheet('e-2', 'up', 'B.xlsx')]]

    async with open_client(_batches_nomad(pages, {'up': 43}, [])) as client:
        batches = await sending().list_batches(client)

    assert [b.samples for b in batches] == [None, None]


@pytest.mark.asyncio
async def test_no_batches_asks_nothing_more():
    queries = []

    def handler(request):
        queries.append(request)
        return httpx.Response(200, json={'data': [], 'pagination': {}})

    async with open_client(handler) as client:
        assert await sending().list_batches(client) == []

    assert len(queries) == 1


@pytest.mark.asyncio
async def test_the_sheets_sent_are_listed_with_their_batch():
    asked = {}

    def handler(request):
        if request.url.path.endswith('/entries/archive/query'):
            asked['query'] = json.loads(request.content)
            ref = entry_ref(DATA_UPLOAD_ID, 'sheet-entry')
            gone = entry_ref('up-deleted', 'sheet-entry')
            return httpx.Response(
                200,
                json={
                    'data': [
                        {
                            'entry_id': 'sent',
                            'archive': {'data': {'derived_entries': [ref]}},
                        },
                        {'entry_id': 'draft', 'archive': {'data': {}}},
                        {
                            'entry_id': 'gone',
                            'archive': {'data': {'derived_entries': [gone]}},
                        },
                    ],
                    'pagination': {},
                },
            )
        asked['uploads'] = request.url.params.get_list('upload_id')
        return httpx.Response(
            200,
            json={'data': [{'upload_id': DATA_UPLOAD_ID, 'upload_name': 'KIT_S_0'}]},
        )

    async with open_client(handler) as client:
        sent = await sending().sent_sheets(client)

    # one request each, not one per sheet; a deleted upload is not sent
    assert asked['query']['required'] == {'data': {'derived_entries': '*'}}
    assert asked['uploads'] == [DATA_UPLOAD_ID, 'up-deleted']
    assert {k: (v.upload_id, v.name) for k, v in sent.items()} == {
        'sent': (DATA_UPLOAD_ID, 'KIT_S_0')
    }


@pytest.mark.asyncio
async def test_many_sent_uploads_are_looked_up_in_parts():
    asked = []
    links = [f'up-{i:03}' for i in range(120)]

    def handler(request):
        if request.url.path.endswith('/entries/archive/query'):
            data = [
                {
                    'entry_id': f'c-{u}',
                    'archive': {'data': {'derived_entries': [entry_ref(u, 's')]}},
                }
                for u in links
            ]
            return httpx.Response(200, json={'data': data, 'pagination': {}})
        ids = request.url.params.get_list('upload_id')
        asked.append(len(ids))
        return httpx.Response(200, json={'data': [{'upload_id': i} for i in ids]})

    async with open_client(handler) as client:
        sent = await sending().sent_sheets(client)

    assert asked == [50, 50, 20]
    assert len(sent) == len(links)
