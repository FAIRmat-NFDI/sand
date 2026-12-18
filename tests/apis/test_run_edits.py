"""The edit job's endpoints against a fake NOMAD: start (with the
running-job guard), status, per-input reports."""

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http import HTTPStatus

import pytest
from nomad_fakes import COLLECTION, UPLOAD, USER, FakeServices, api, note

from sand.apis.routers import edit_job
from sand.rules.job_status import STALE_JOB_S
from sand.services.nomad_api import NomadAPIError
from sand.sheet_edit.session import CONFIRMATIONS_FILE, ORIGINAL_FILE, STATUS_FILE

pytestmark = pytest.mark.asyncio

EDIT_ACTION = 'sand.actions.edit:edit_action_entry_point'


@dataclass
class FakeStarter:
    started: list[tuple[str, object]] = field(default_factory=list)
    failing: bool = False

    async def __call__(self, action_id, data):
        if self.failing:
            raise RuntimeError('temporal unreachable')
        self.started.append((action_id, data))
        return f'job-{len(self.started)}'


@pytest.fixture
def services(synthetic_xlsx) -> FakeServices:
    services = FakeServices()
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx
    services.inputs = [note('n1', 'speed 4000')]
    return services


@pytest.fixture
def starter(monkeypatch) -> FakeStarter:
    starter = FakeStarter()
    monkeypatch.setattr(edit_job, '_start_action', starter)
    return starter


async def start(services):
    async with api(services) as client:
        return await client.post(
            f'/api/input-collections/{UPLOAD}/edit-async',
            params={'collection_entry_id': COLLECTION},
        )


async def get(services, path):
    async with api(services) as client:
        return await client.get(
            f'/api/input-collections/{UPLOAD}/{path}',
            params={'collection_entry_id': COLLECTION},
        )


def status_file(services) -> dict:
    return json.loads(services.writer.files[STATUS_FILE])


def put_status(services, phase, collection=COLLECTION, age_s=0, **fields):
    at = datetime.now(timezone.utc) - timedelta(seconds=age_s)
    services.writer.files[STATUS_FILE] = json.dumps(
        {
            'job_id': 'job-0',
            'phase': phase,
            'collection_entry_id': collection,
            'updated_at': at.isoformat(),
            'inputs': [],
            **fields,
        }
    ).encode()


async def test_start_reserves_the_status_and_starts_the_action(services, starter):
    response = await start(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json() == {'job_id': 'job-1'}
    [(action_id, data)] = starter.started
    assert action_id == EDIT_ACTION
    assert (data.upload_id, data.user_id, data.collection_entry_id) == (
        UPLOAD,
        USER,
        COLLECTION,
    )
    # the reservation guards the window until the workflow's first snapshot
    reserved = status_file(services)
    assert reserved['phase'] == 'starting'
    assert reserved['collection_entry_id'] == COLLECTION
    assert reserved['inputs'] == []
    assert datetime.fromisoformat(reserved['updated_at']).tzinfo is not None


@pytest.mark.parametrize('phase', ['starting', 'interpreting'])
async def test_a_running_job_refuses_a_second_start(services, starter, phase):
    put_status(services, phase)

    response = await start(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'being read' in response.json()['detail']
    assert starter.started == []
    assert status_file(services)['phase'] == phase  # untouched


@pytest.mark.parametrize(
    'phase, age_s',
    [('completed', 0), ('failed', 0), ('interpreting', STALE_JOB_S + 1)],
)
async def test_a_finished_or_stale_job_does_not_block(services, starter, phase, age_s):
    put_status(services, phase, age_s=age_s)

    response = await start(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert len(starter.started) == 1


async def test_another_collections_running_job_blocks_too(services, starter):
    # the sheet, the status and the final file are the upload's
    put_status(services, 'interpreting', collection='collection-2')

    response = await start(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert starter.started == []


async def test_another_collections_finished_job_does_not_block(services, starter):
    put_status(services, 'completed', collection='collection-2')

    response = await start(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert status_file(services)['collection_entry_id'] == COLLECTION


async def test_an_unreadable_updated_at_does_not_block(services, starter):
    put_status(services, 'interpreting', updated_at='yesterday')

    response = await start(services)

    assert response.status_code == HTTPStatus.OK, response.text


async def test_two_starts_at_once_give_one_job(services, starter):
    responses = await asyncio.gather(start(services), start(services))

    assert sorted(r.status_code for r in responses) == [
        HTTPStatus.OK,
        HTTPStatus.CONFLICT,
    ]
    assert len(starter.started) == 1


async def test_no_uploaded_sheet(services, starter):
    del services.writer.files[ORIGINAL_FILE]

    response = await start(services)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()['detail'] == 'no sheet was uploaded here'
    assert starter.started == []
    assert STATUS_FILE not in services.writer.files


async def test_no_inputs(services, starter):
    services.inputs = []

    response = await start(services)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()['detail'] == 'nothing to apply: add an update first'
    assert starter.started == []


async def test_every_input_deleted_after_a_job_still_runs(services, starter):
    # the last job's sheet holds the deleted inputs' edits: a job with no
    # inputs writes the original back
    services.inputs = []
    services.writer.files[STATUS_FILE] = json.dumps(
        {
            'job_id': 'job-0',
            'phase': 'completed',
            'collection_entry_id': COLLECTION,
            'inputs': [{'input': 1, 'entry_id': 'n1', 'ready': [], 'confirmed': []}],
        }
    ).encode()

    response = await start(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert len(starter.started) == 1


async def test_an_input_still_transcribing(services, starter):
    services.inputs.append(note('a1', None))

    response = await start(services)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()['detail'] == (
        '1 input(s) not transcribed or processed yet; try again in a moment'
    )
    assert starter.started == []
    assert STATUS_FILE not in services.writer.files


async def test_a_start_that_fails_releases_the_reservation(services, starter):
    starter.failing = True

    response = await start(services)

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()['detail'] == (
        'could not start the edit job: temporal unreachable'
    )
    released = status_file(services)
    assert released['phase'] == 'failed'
    assert released['error'] == 'could not start the edit job: temporal unreachable'
    # and the next start goes through
    starter.failing = False
    assert (await start(services)).status_code == HTTPStatus.OK


async def test_the_last_runs_reports_stay_shown_while_a_job_starts(services, starter):
    """Until the job's first status, the page shows them, not every
    update as being read; another collection's are not kept."""
    reports = [{'input': 1, 'entry_id': 'n1', 'ready': []}]
    put_status(services, 'completed', inputs=reports)

    assert (await start(services)).status_code == HTTPStatus.OK
    assert status_file(services)['inputs'] == reports

    put_status(services, 'completed', collection='other', inputs=reports)
    assert (await start(services)).status_code == HTTPStatus.OK
    assert status_file(services)['inputs'] == []


async def test_a_failed_start_keeps_the_last_runs_reports(services, starter):
    ready = [{'key': 'k1', 'line': 'a'}]
    reports = [{'input': 1, 'entry_id': 'n1', 'text': 'speed 4000', 'ready': ready}]
    put_status(services, 'completed', inputs=reports)
    starter.failing = True

    assert (await start(services)).status_code == HTTPStatus.BAD_GATEWAY
    assert status_file(services)['inputs'] == reports
    # shown only: a stale tab's Confirm all of them is refused
    async with api(services) as client:
        confirmed = await client.post(
            f'/api/input-collections/{UPLOAD}/edits/confirm',
            params={'collection_entry_id': COLLECTION},
            json={'keys': ['k1']},
        )
    assert confirmed.status_code == HTTPStatus.CONFLICT
    assert 'failed' in confirmed.json()['detail']
    assert CONFIRMATIONS_FILE not in services.writer.files


async def test_a_release_that_fails_still_reports_the_start_error(services, starter):
    starter.failing = True
    services.writer.writes_allowed = 1  # the reservation, then NOMAD is down

    response = await start(services)

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()['detail'] == (
        'could not start the edit job: temporal unreachable'
    )
    assert status_file(services)['phase'] == 'starting'  # not released


async def test_nomad_error_while_checking(services, starter):
    async def refuse(client, upload_id, name, *, wait=True):
        raise NomadAPIError(404, 'Upload upload-1 does not exist', step='upload_status')

    services.writer.read_json = refuse

    response = await start(services)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert starter.started == []


async def test_nomad_error_while_collecting_writes_no_reservation(services, starter):
    async def refuse(client, upload_id, collection_entry_id):
        raise NomadAPIError(400, 'not an input collection', step='collect_inputs')

    services.collect_inputs = refuse

    response = await start(services)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert starter.started == []
    assert STATUS_FILE not in services.writer.files


async def test_status_is_the_file_for_this_collection(services):
    put_status(services, 'interpreting', inputs_done=1, inputs_total=2)

    response = await get(services, 'edit-status')

    assert response.status_code == HTTPStatus.OK
    assert response.json()['phase'] == 'interpreting'
    assert response.json()['inputs_done'] == 1


async def test_a_stale_job_is_reported_as_failed(services):
    # the page waits on any phase but completed/failed: a job that
    # stopped answering must not hold it forever
    put_status(services, 'starting', age_s=STALE_JOB_S + 1, model='gemini/test')

    response = await get(services, 'edit-status')

    assert response.status_code == HTTPStatus.OK
    status = response.json()
    assert (status['phase'], status['stale']) == ('failed', True)
    assert 'stopped' in status['error']
    assert status['model'] == 'gemini/test'  # the rest of the file comes through
    assert status_file(services)['phase'] == 'starting'  # the file is not touched

    put_status(services, 'starting', age_s=STALE_JOB_S - 60)
    assert (await get(services, 'edit-status')).json()['phase'] == 'starting'


@pytest.mark.parametrize('path', ['edit-status', 'edits'])
async def test_no_status_or_another_collections_is_404(services, path):
    assert (await get(services, path)).status_code == HTTPStatus.NOT_FOUND
    put_status(services, 'completed', collection='collection-2')
    assert (await get(services, path)).status_code == HTTPStatus.NOT_FOUND


async def test_reports_are_the_inputs_of_the_status(services):
    report = {
        'input': 1,
        'entry_id': 'n1',
        'text': 'speed 4000',
        'preview': '2: Spin Coating · Rotation speed [rpm]: 3000 → 4000, samples 1–3',
        'ready': [{'key': 'k1', 'line': '...'}],
        'confirmed': [],
        'cells_written': 0,
        'refused': [],
    }
    put_status(services, 'interpreting', inputs=[report], inputs_done=1, inputs_total=2)

    response = await get(services, 'edit-status')

    assert response.status_code == HTTPStatus.OK
    assert response.json()['inputs'] == [
        {
            **report,
            'confirmed_since': [],
            'unconfirmed_since': [],
            'held': [],
            'decide_again': False,
            'rejected_since': [],
            'unrejected_since': [],
            'rejected': [],
        }
    ]
