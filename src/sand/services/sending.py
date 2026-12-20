"""The sheet's way into NOMAD's data: sent to an upload of its own, where
NOMAD's parsers read it into a batch and its samples; and what is there
already, the batches and the Nomad IDs in use."""

import posixpath
import time
from collections import Counter
from dataclasses import dataclass
from http import HTTPStatus

import httpx
from nomad.utils import generate_entry_id

from sand.services.input_collections import (
    INPUT_COLLECTION_M_DEF,
    EntryHandle,
    InputCollectionsService,
)
from sand.services.nomad_api import (
    UNPROCESSED_DIR,
    XLSX_CONTENT_TYPE,
    NomadAPIError,
    check_response,
    create_upload,
    delete_upload,
    entry_id_from_ref,
    entry_ref,
    upload_id_from_ref,
    upload_name,
)

# The lab's batch sheets in NOMAD: the Excel files its parser reads into a
# batch, its samples and their process steps
BATCH_SHEET_PARSER = 'nomad_perotf.parsers:perotf_experiment_parser'
BATCH_SAMPLE_M_DEF = 'nomad_perotf.schema_packages.perotf_package.peroTF_Sample'

UPLOADS_PER_REQUEST = 50  # ids in one query string: servers cap its length

# collection entry id -> the data upload its last send made, written before
# the sheet goes there: an upload a failed send left unlinked is found again
SENDING_FILE = f'{UNPROCESSED_DIR}/sending.json'


@dataclass
class BatchSummary:
    upload_id: str
    entry_id: str
    name: str  # the Excel's file name without '.xlsx'
    created: str | None  # entry_create_time, ISO 8601
    published: bool
    # the parser's sample entries in the upload; None with more than one
    # sheet there, whose samples can't be told apart
    samples: int | None
    state: str  # 'read', 'reading', or 'failed': NOMAD's parser could not
    project: str = ''  # the upload's name: NOMAD's GUI calls uploads projects


@dataclass
class SentBatch:
    """Where a sheet was sent: the batch's upload and its sheet entry."""

    upload_id: str
    entry_id: str
    name: str  # the upload's, the batch's name


def _batch_state(entry: dict) -> str:
    """From NOMAD's search index. An entry the parser failed on is indexed
    without a status, only `processed` false; one not processed yet is
    not indexed at all."""
    status = entry.get('process_status')
    if status == 'SUCCESS' or entry.get('processed'):
        return 'read'
    if status in ('PENDING', 'RUNNING', 'WAITING_FOR_RESULT'):
        return 'reading'
    return 'failed'


def _sent_in(archive: dict) -> EntryHandle | None:
    """The collection's link to its sent sheet (`derived_entries`)."""
    data = archive.get('data')
    refs = data.get('derived_entries') if isinstance(data, dict) else None
    if not refs:
        return None
    return EntryHandle(
        upload_id=upload_id_from_ref(refs[0]), entry_id=entry_id_from_ref(refs[0])
    )


class SendingService:
    def __init__(self, collections: InputCollectionsService) -> None:
        # the sheet's own upload: its files, and its collection, which
        # links the sent sheet
        self._collections = collections
        self._writer = collections.writer

    async def list_batches(self, client: httpx.AsyncClient) -> list[BatchSummary]:
        """The user's batch sheets in NOMAD, newest first, published ones
        too: a new batch can start from one."""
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
                    'query': {'parser_name': BATCH_SHEET_PARSER},
                    'required': {
                        'include': [
                            'entry_id',
                            'upload_id',
                            'mainfile',
                            'entry_create_time',
                            'published',
                            'process_status',
                            'processed',
                            'upload_name',
                        ]
                    },
                    'pagination': pagination,
                },
            )
            check_response(response, step='list_batches')
            body = response.json()
            page = body.get('data', [])
            entries.extend(page)
            page_after_value = body.get('pagination', {}).get('next_page_after_value')
            if not page_after_value or not page:
                break
        samples = await self._samples_per_upload(
            client, sorted({e['upload_id'] for e in entries})
        )
        sheets = Counter(e['upload_id'] for e in entries)
        return [
            BatchSummary(
                upload_id=e['upload_id'],
                entry_id=e['entry_id'],
                name=posixpath.splitext(posixpath.basename(e.get('mainfile', '')))[0],
                created=e.get('entry_create_time'),
                published=bool(e.get('published')),
                samples=(
                    samples.get(e['upload_id'], 0)
                    if sheets[e['upload_id']] == 1
                    else None
                ),
                state=_batch_state(e),
                project=e.get('upload_name') or '',
            )
            for e in entries
        ]

    async def _samples_per_upload(
        self, client: httpx.AsyncClient, upload_ids: list[str]
    ) -> dict[str, int]:
        if not upload_ids:
            return {}
        response = await client.post(
            '/entries/query',
            json={
                'owner': 'user',
                'query': {
                    'section_defs.definition_qualified_name': BATCH_SAMPLE_M_DEF,
                    'upload_id:any': upload_ids,
                },
                'pagination': {'page_size': 0},
                'aggregations': {
                    'per_upload': {
                        'terms': {'quantity': 'upload_id', 'size': len(upload_ids)}
                    }
                },
            },
        )
        check_response(response, step='samples_per_upload')
        buckets = response.json()['aggregations']['per_upload']['terms']['data']
        return {b['value']: b['count'] for b in buckets}

    async def send_sheet(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
        file_name: str,
        sheet: bytes,
    ) -> SentBatch:
        """Put the sheet into a new upload of its own, where NOMAD's parsers
        read it into entries, and link the sheet's entry from the
        collection (`derived_entries`). The work upload stays apart: it can
        stay private when the data upload is published.

        Only for a collection that links no upload (`sent_sheet`, waited):
        the upload an earlier send left (`SENDING_FILE`) is deleted first."""
        mainfile = await self._collections.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        sending = await self.take_back_left(client, upload_id, collection_entry_id)
        data_upload_id = await create_upload(
            client, upload_name=posixpath.splitext(file_name)[0]
        )
        try:
            await self._writer.write_json(
                client,
                upload_id,
                SENDING_FILE,
                {**sending, collection_entry_id: data_upload_id},
            )
            await self._writer.upload_raw_file(
                client, data_upload_id, file_name, sheet, XLSX_CONTENT_TYPE
            )
        except (NomadAPIError, httpx.HTTPError) as exc:
            # an upload without its sheet is of no use: take it back. A PUT
            # can also land and time out, and the sheet then is in it
            if await self._take_back(client, data_upload_id):
                if isinstance(exc, NomadAPIError):
                    raise
                raise NomadAPIError(
                    0, f'{exc}; nothing was sent, try again', step='send_sheet'
                ) from exc
            raise NomadAPIError(
                getattr(exc, 'status_code', 0),
                f'{exc}; upload {data_upload_id} may hold the Excel: delete it '
                'before sending again',
                step='send_sheet',
            ) from exc
        sent = EntryHandle(
            upload_id=data_upload_id,
            entry_id=generate_entry_id(data_upload_id, file_name),
        )
        try:
            async with self._collections.collection_lock(upload_id, mainfile):
                archive = await self._writer.read_archive(client, upload_id, mainfile)
                data = archive.get('data')
                if not isinstance(data, dict):
                    raise NomadAPIError(
                        0,
                        f'Experiment mainfile {mainfile} has no data section',
                        step='read_collection',
                    )
                data['derived_entries'] = [entry_ref(sent.upload_id, sent.entry_id)]
                await self._collections.write_and_wait(
                    client, upload_id, mainfile, archive
                )
        except (NomadAPIError, httpx.HTTPError) as exc:
            await self._unsend(client, upload_id, mainfile, sent, exc)
        # the upload is named as the batch (`create_upload` above)
        return SentBatch(
            sent.upload_id, sent.entry_id, posixpath.splitext(file_name)[0]
        )

    async def take_back_left(
        self, client: httpx.AsyncClient, upload_id: str, collection_entry_id: str
    ) -> dict:
        """Delete the upload an earlier send of this collection left
        (`SENDING_FILE`); returns the record. Only for a collection that
        links no upload."""
        sending = await self._writer.read_json(client, upload_id, SENDING_FILE) or {}
        left = sending.get(collection_entry_id)
        if left and not await self._take_back(client, left):
            raise NomadAPIError(
                HTTPStatus.CONFLICT,
                f'an earlier send left upload {left}, not linked to this draft: '
                'delete it before sending again',
                step='send_sheet',
            )
        return sending

    async def _unsend(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        mainfile: str,
        sent: EntryHandle,
        error: Exception,
    ) -> None:
        """After the link failed: fine if it landed all the same (a write
        that timed out). Else the unlinked upload goes, or a second send
        would put the same samples into NOMAD twice."""
        status = getattr(error, 'status_code', 0)
        try:
            # waits until the upload is idle: a timed-out write lands first
            archive = await self._writer.read_archive(client, upload_id, mainfile)
        except (NomadAPIError, httpx.HTTPError):
            # deleting a linked upload would leave a link to nothing
            raise NomadAPIError(
                status,
                f'{error}; the Excel is in upload {sent.upload_id}, maybe not '
                'linked to this draft: open this draft again to see. If it is '
                'not, try again: that upload is deleted first',
                step='link_sent_sheet',
            ) from error
        if _sent_in(archive) == sent:
            return
        if await self._take_back(client, sent.upload_id):
            raise NomadAPIError(
                status, f'{error}; nothing was sent, try again', step='link_sent_sheet'
            ) from error
        raise NomadAPIError(
            status,
            f'{error}; the Excel is in upload {sent.upload_id} but not linked '
            'to this draft: try again, that upload is deleted first',
            step='link_sent_sheet',
        ) from error

    async def _take_back(self, client: httpx.AsyncClient, data_upload_id: str) -> bool:
        """Delete a data upload; False if it stays."""
        try:
            # NOMAD refuses to delete while it parses the sheet
            await self._writer.wait_until_writable(
                client,
                data_upload_id,
                time.monotonic() + self._writer.write_timeout_s,
                'the sent sheet',
            )
            await delete_upload(client, data_upload_id)
        except NomadAPIError as exc:
            return exc.status_code == HTTPStatus.NOT_FOUND  # gone already
        except httpx.HTTPError:
            return False
        return True

    async def sent_sheets(self, client: httpx.AsyncClient) -> dict[str, SentBatch]:
        """Collection entry id -> where that sheet was sent, for each of the
        user's sheets sent; in a few requests, not one per sheet. As
        `sent_sheet`: an upload deleted since does not count. Read from the
        processed archives: a link still being processed is missed here,
        `sent_sheet` (the raw file) finds it."""
        links: dict[str, EntryHandle] = {}
        page_after_value = None
        while True:
            pagination: dict = {'page_size': 100}
            if page_after_value:
                pagination['page_after_value'] = page_after_value
            response = await client.post(
                '/entries/archive/query',
                json={
                    'owner': 'user',
                    'query': {
                        'section_defs.definition_qualified_name': (
                            INPUT_COLLECTION_M_DEF
                        ),
                        'published': False,
                    },
                    'required': {'data': {'derived_entries': '*'}},
                    'pagination': pagination,
                },
            )
            check_response(response, step='sent_sheets')
            body = response.json()
            page = body.get('data', [])
            for item in page:
                sent = _sent_in(item.get('archive') or {})
                if sent is not None:
                    links[item['entry_id']] = sent
            page_after_value = body.get('pagination', {}).get('next_page_after_value')
            if not page_after_value or not page:
                break
        if not links:
            return {}
        upload_ids = sorted({sent.upload_id for sent in links.values()})
        names: dict[str, str] = {}
        for start in range(0, len(upload_ids), UPLOADS_PER_REQUEST):
            chunk = upload_ids[start : start + UPLOADS_PER_REQUEST]
            response = await client.get(
                '/uploads',
                params=[('upload_id', i) for i in chunk] + [('page_size', len(chunk))],
            )
            check_response(response, step='sent_sheets')
            for upload in response.json().get('data', []):
                names[upload['upload_id']] = upload.get('upload_name') or ''
        return {
            entry_id: SentBatch(sent.upload_id, sent.entry_id, names[sent.upload_id])
            for entry_id, sent in links.items()
            if sent.upload_id in names
        }

    async def lab_ids_in_use(
        self, client: httpx.AsyncClient, lab_ids: list[str]
    ) -> list[str]:
        """Those of `lab_ids` an entry has already. Searched as NOMAD's
        parsers look a sample up by its Nomad ID (owner 'all': published
        ones under embargo too), where a second sample of that ID leaves
        its measurements without a sample."""
        wanted = set(lab_ids)
        used: set[str] = set()
        page_after_value = None
        while wanted:
            pagination: dict = {'page_size': 100}
            if page_after_value:
                pagination['page_after_value'] = page_after_value
            response = await client.post(
                '/entries/query',
                json={
                    'owner': 'all',
                    'query': {'results.eln.lab_ids:any': sorted(wanted)},
                    'required': {'include': ['results.eln.lab_ids']},
                    'pagination': pagination,
                },
            )
            check_response(response, step='lab_ids_in_use')
            body = response.json()
            page = body.get('data', [])
            for entry in page:
                eln = (entry.get('results') or {}).get('eln') or {}
                used |= wanted & set(eln.get('lab_ids') or [])
            page_after_value = body.get('pagination', {}).get('next_page_after_value')
            if not page_after_value or not page or used == wanted:
                break
        return [i for i in lab_ids if i in used]

    async def sent_sheet(
        self,
        client: httpx.AsyncClient,
        upload_id: str,
        collection_entry_id: str,
        *,
        wait: bool = False,
    ) -> SentBatch | None:
        """Where the sheet was sent (`send_sheet`), None if not yet, or if
        that upload was deleted in NOMAD since: the sheet can go again.
        `wait`: once the upload is idle, so a link written by a send that
        timed out has landed."""
        mainfile = await self._collections.resolve_collection_mainfile(
            client, upload_id, collection_entry_id
        )
        archive = await self._writer.read_archive(
            client, upload_id, mainfile, wait=wait
        )
        sent = _sent_in(archive)
        if sent is None:
            return None
        name = await upload_name(client, sent.upload_id)
        if name is None:
            return None
        return SentBatch(sent.upload_id, sent.entry_id, name)
