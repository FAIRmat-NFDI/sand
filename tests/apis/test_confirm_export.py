"""Confirm all and downloading the final sheet, against a fake NOMAD."""

import asyncio
import json
from datetime import datetime, timezone
from http import HTTPStatus

import pytest
from nomad_fakes import COLLECTION, UPLOAD, USER, USERNAME, FakeServices, api, note

from sand.services.nomad_api import XLSX_CONTENT_TYPE
from sand.sheet_edit import changelog
from sand.sheet_edit.session import (
    CHANGELOG_FILE,
    CONFIRMATIONS_FILE,
    FINAL_FILE,
    ORIGINAL_FILE,
    STATUS_FILE,
)
from sand.sheet_edit.workbook import sha256

pytestmark = pytest.mark.asyncio

READY = [{'key': 'k1', 'line': 'speed 3000 → 4000'}, {'key': 'k2', 'line': '...'}]


@pytest.fixture
def services() -> FakeServices:
    services = FakeServices()
    services.inputs = [note('n1', 'speed 4000')]
    return services


def put_status(services, phase='completed', collection=COLLECTION, **fields):
    services.writer.files[STATUS_FILE] = json.dumps(
        {
            'job_id': 'job-0',
            'phase': phase,
            'collection_entry_id': collection,
            'updated_at': datetime.now(timezone.utc).isoformat(),
            'inputs': [
                {
                    'input': 1,
                    'entry_id': 'n1',
                    'text': 'speed 4000',
                    'ready': READY,
                    'confirmed': [],
                }
            ],
            **fields,
        }
    ).encode()


DECIDED = {
    'input': 1,
    'entry_id': 'n1',
    'text': 'speed 4000',
    'ready': READY,
    'confirmed': ['k1', 'k2'],
}


def put_final(services, xlsx: bytes, **status):
    """A completed job whose final sheet is the original (an empty log),
    with every edit of its one update confirmed."""
    log = changelog.changelog(xlsx, [], {}, 'gemini/test v1')
    services.writer.files[CHANGELOG_FILE] = changelog.to_json(log).encode()
    services.writer.files[FINAL_FILE] = xlsx
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps(
        {
            key: {'by': 'user', 'at': '2026-10-28T12:16:05+00:00', 'input': 'n1'}
            for key in ('k1', 'k2')
        }
    ).encode()
    services.inputs = [note('n1', 'speed 4000')]
    put_status(services, final=sha256(xlsx), **{'inputs': [DECIDED], **status})


def confirmations(services) -> dict:
    return json.loads(services.writer.files[CONFIRMATIONS_FILE])


async def confirm(services, keys):
    async with api(services) as client:
        return await client.post(
            f'/api/input-collections/{UPLOAD}/edits/confirm',
            params={'collection_entry_id': COLLECTION},
            json={'keys': keys},
        )


async def get(services, path, **params):
    async with api(services) as client:
        return await client.get(
            f'/api/input-collections/{UPLOAD}/{path}',
            params={'collection_entry_id': COLLECTION, **params},
        )


# --- confirm ----------------------------------------------------------------------


async def test_confirm_records_who_and_when(services):
    put_status(services, 'completed')

    response = await confirm(services, ['k1', 'k2'])

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json() == {'confirmed': ['k1', 'k2']}
    record = confirmations(services)['k1']
    assert record['by'] == USERNAME
    at = datetime.fromisoformat(record['at'])
    assert at.tzinfo is not None
    assert abs((datetime.now(timezone.utc) - at).total_seconds()) < 60  # noqa: PLR2004


async def test_a_confirmed_key_keeps_its_first_record(services):
    # confirmed and written by an earlier Confirm all
    put_status(
        services,
        inputs=[
            {
                'input': 1,
                'entry_id': 'n1',
                'text': 'speed 4000',
                'ready': READY,
                'confirmed': ['k1'],
            }
        ],
    )
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps(
        {'k1': {'by': 'user', 'at': '2026-10-28T12:16:05+00:00', 'input': 'n1'}}
    ).encode()

    response = await confirm(services, ['k2'])

    assert response.json() == {'confirmed': ['k1', 'k2']}
    records = confirmations(services)
    assert records['k1'] == {
        'by': 'user',
        'at': '2026-10-28T12:16:05+00:00',
        'input': 'n1',
    }
    assert records['k2']['by'] == USERNAME


async def test_an_edit_with_a_check_is_confirmed_with_the_others(services):
    marked = {'key': 'k3', 'line': '...', 'checks': ["'4400' is not in your words"]}
    put_status(
        services,
        'completed',
        inputs=[
            {
                'input': 1,
                'entry_id': 'n1',
                'text': 'speed 4000',
                'ready': [*READY, marked],
            }
        ],
    )

    response = await confirm(services, ['k1', 'k2', 'k3'])
    assert response.json() == {'confirmed': ['k1', 'k2', 'k3']}
    assert set(confirmations(services)) == {'k1', 'k2', 'k3'}


async def test_two_confirm_alls_at_once_confirm_once(services):
    # two tabs: the second sees the first's confirmations, not settled
    put_status(services, 'completed')

    responses = await asyncio.gather(
        confirm(services, ['k1', 'k2']), confirm(services, ['k1', 'k2'])
    )

    assert sorted(r.status_code for r in responses) == [
        HTTPStatus.OK,
        HTTPStatus.CONFLICT,
    ]
    assert sorted(confirmations(services)) == ['k1', 'k2']


async def test_confirming_an_input_again_drops_its_lost_confirmations(services):
    # k0 and k5 were n1's edits before an earlier input changed; n2's stays
    put_status(
        services,
        inputs=[
            {
                'input': 1,
                'entry_id': 'n1',
                'text': 'speed 4000',
                'ready': READY,
                'confirmed': [],
            }
        ],
    )
    record = {'by': 'user', 'at': '2026-10-28T12:16:05+00:00'}
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps(
        {
            'k0': {**record, 'input': 'n1'},
            'k5': {**record, 'input': 'n1'},
            'k9': {**record, 'input': 'n2'},
        }
    ).encode()

    assert (await confirm(services, ['k1', 'k2'])).status_code == HTTPStatus.OK
    assert sorted(confirmations(services)) == ['k1', 'k2', 'k9']


async def test_by_falls_back_to_the_user_id(services):
    put_status(services, 'completed')
    services.me = {'user_id': USER}

    await confirm(services, ['k1', 'k2'])

    assert confirmations(services)['k1']['by'] == USER


async def test_a_failed_write_leaves_the_file_and_reports(services):
    put_status(services, 'completed')
    services.writer.writes_allowed = 0

    response = await confirm(services, ['k1', 'k2'])

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert CONFIRMATIONS_FILE not in services.writer.files


async def test_confirm_all_waits_for_a_running_job(services):
    # what it confirms is what the page showed of a finished run
    put_status(services, 'interpreting')

    response = await confirm(services, ['k1', 'k2'])

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == (
        'the updates are being read; confirm when it has finished'
    )


async def test_only_a_ready_edit_of_the_last_job_can_be_confirmed(services):
    put_status(services, 'completed')

    response = await confirm(services, ['k1', 'k9', 'k8'])

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()['detail'] == 'not a ready edit of the last job: k8, k9'
    assert CONFIRMATIONS_FILE not in services.writer.files


async def test_no_keys(services):
    put_status(services, 'completed')

    assert (await confirm(services, [])).status_code == HTTPStatus.BAD_REQUEST


async def test_no_job_yet(services):
    assert (await confirm(services, ['k1'])).status_code == HTTPStatus.NOT_FOUND


async def test_a_damaged_confirmations_file_is_never_overwritten(services):
    put_status(services, 'completed')
    services.writer.files[CONFIRMATIONS_FILE] = b'{"k1": "yes"}'

    response = await confirm(services, ['k1', 'k2'])

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'].startswith('confirmations file damaged')
    assert services.writer.files[CONFIRMATIONS_FILE] == b'{"k1": "yes"}'


async def test_a_confirmation_names_its_input(services):
    put_status(
        services,
        'completed',
        inputs=[
            {
                'input': 1,
                'entry_id': 'n1',
                'text': 'speed 4000',
                'ready': READY,
                'confirmed': [],
            }
        ],
    )

    await confirm(services, ['k1', 'k2'])

    record = json.loads(services.writer.files[CONFIRMATIONS_FILE])['k1']
    assert record['input'] == 'n1'


async def test_words_revised_since_the_run_are_not_confirmed(services):
    services.inputs = [note('n1', 'time 1 is 1100')]
    put_status(
        services,
        'completed',
        inputs=[
            {
                'input': 1,
                'entry_id': 'n1',
                'text': 'time 1 is 1000',
                'ready': READY,
                'confirmed': [],
            }
        ],
    )

    response = await confirm(services, ['k1', 'k2'])

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == (
        'the words of an input changed since the last run; apply the updates again, then confirm'
    )
    assert CONFIRMATIONS_FILE not in services.writer.files
    # the same words: confirmed
    services.inputs = [note('n1', 'time 1 is 1000')]
    assert (await confirm(services, ['k1', 'k2'])).status_code == HTTPStatus.OK


async def test_the_status_shows_a_confirmation_as_waiting_for_the_next_run(services):
    put_status(services, 'completed')
    await confirm(services, ['k1', 'k2'])

    [report] = (await get(services, 'edit-status')).json()['inputs']
    assert report['confirmed'] == ['k1', 'k2']
    assert report['confirmed_since'] == ['k1', 'k2']


async def test_a_confirmation_the_job_applied_is_not_since(services):
    put_status(
        services,
        'completed',
        inputs=[{'input': 1, 'entry_id': 'n1', 'ready': READY, 'confirmed': ['k1']}],
    )
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps(
        {
            'k1': {'by': 'user', 'at': '2026-10-28T12:16:05+00:00', 'input': 'n1'},
            'k9': {'by': 'user', 'at': '2026-10-28T12:16:05+00:00', 'input': 'n1'},
        }
    ).encode()

    [report] = (await get(services, 'edit-status')).json()['inputs']

    assert report['confirmed'] == ['k1']
    assert report['confirmed_since'] == []  # k9 is nobody's ready edit


async def test_a_damaged_confirmations_file_does_not_break_the_status(services):
    put_status(services, 'completed')
    services.writer.files[CONFIRMATIONS_FILE] = b'not json'

    response = await get(services, 'edit-status')

    assert response.status_code == HTTPStatus.OK
    assert response.json()['inputs'][0]['confirmed_since'] == []


# --- final sheet ------------------------------------------------------------------


async def download(services):
    """The final sheet; the notes list must tell the page the same: the
    reason it is refused for, or none."""
    response = await get(services, 'final-sheet')
    block = (await get(services, 'inputs')).json()['sheet_block']
    if response.status_code == HTTPStatus.OK:
        assert block is None
    elif block is not None:
        assert response.json()['detail'] == block
    else:
        # what only reading the file tells
        assert response.json()['detail'] in (
            'no edited Excel stored',
            'this draft has no Excel',
            'the stored Excel is not the one the last job recorded; run the job again',
        )
    return response


async def test_the_final_sheet_downloads_under_the_experiments_name(
    services, synthetic_xlsx
):
    put_final(services, synthetic_xlsx)

    response = await download(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.content == synthetic_xlsx
    assert response.headers['content-type'] == XLSX_CONTENT_TYPE
    assert response.headers['content-disposition'] == (
        'attachment; filename="batch 7.xlsx"; filename*=UTF-8\'\'batch%207.xlsx'
    )


async def test_no_download_after_a_written_update_was_withdrawn(
    services, synthetic_xlsx
):
    # the job wrote k1 and k2; their update was revised since, both gone
    put_final(services, synthetic_xlsx)
    services.writer.files[CONFIRMATIONS_FILE] = b'{}'

    response = await download(services)
    assert response.status_code == HTTPStatus.CONFLICT
    assert 'being written again' in response.json()['detail']


async def test_no_download_after_a_rejection_was_taken_back(services, synthetic_xlsx):
    """Finding R: the updates after it were confirmed on a sheet without
    the edit; the next run takes them out."""
    put_final(services, synthetic_xlsx, inputs=[{**DECIDED, 'rejected': ['k1']}])
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps(
        {'k2': {'by': 'user', 'at': '2026-10-28T12:16:05+00:00', 'input': 'n1'}}
    ).encode()

    response = await download(services)
    assert response.status_code == HTTPStatus.CONFLICT
    assert 'being written again' in response.json()['detail']


async def test_no_download_while_an_edit_waits_for_a_decision(services, synthetic_xlsx):
    put_final(services, synthetic_xlsx, inputs=[{**DECIDED, 'confirmed': ['k1']}])
    services.writer.files[CONFIRMATIONS_FILE] = json.dumps(
        {'k1': {'by': 'user', 'at': '2026-10-28T12:16:05+00:00', 'input': 'n1'}}
    ).encode()

    response = await download(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == (
        'decide every edit first: 1 waiting for a decision'
    )


async def test_no_download_while_an_update_is_not_read(services, synthetic_xlsx):
    put_final(services, synthetic_xlsx)
    services.inputs = [note('n1', 'speed 4000'), note('n2', 'speed 5000')]

    response = await download(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'not read yet' in response.json()['detail']


async def test_no_download_after_an_update_was_deleted(services, synthetic_xlsx):
    put_final(services, synthetic_xlsx)
    services.inputs = []

    response = await download(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'deleted' in response.json()['detail']


async def test_a_name_in_any_script_downloads(services, synthetic_xlsx):
    put_final(services, synthetic_xlsx)
    services.name = 'Batch 7 – 测试 "x"'

    response = await download(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.headers['content-disposition'] == (
        'attachment; filename="Batch 7 _ __ _x_.xlsx"; '
        "filename*=UTF-8''Batch%207%20%E2%80%93%20%E6%B5%8B%E8%AF%95%20%22x%22.xlsx"
    )


@pytest.mark.parametrize('phase', ['starting', 'interpreting', 'writing-sheet'])
async def test_no_download_while_a_job_runs(services, synthetic_xlsx, phase):
    put_final(services, synthetic_xlsx, phase=phase)

    response = await download(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == 'the updates are being read; wait for it'


async def test_no_download_after_a_failed_job(services, synthetic_xlsx):
    put_final(services, synthetic_xlsx, phase='failed', error='provider down')

    response = await download(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'did not complete' in response.json()['detail']


async def test_a_sheet_that_is_not_the_jobs_is_refused(services, synthetic_xlsx):
    put_final(services, synthetic_xlsx)
    services.writer.files[FINAL_FILE] = synthetic_xlsx + b'x'

    response = await download(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'not the one the last job recorded' in response.json()['detail']


async def test_no_final_sheet_stored(services, synthetic_xlsx):
    put_final(services, synthetic_xlsx)
    del services.writer.files[FINAL_FILE]

    assert (await download(services)).status_code == HTTPStatus.NOT_FOUND


# --- the edited sheet before any job: the uploaded one (#144) -----------------


async def test_the_uploaded_sheet_downloads_before_any_job(services, synthetic_xlsx):
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx
    services.inputs = []

    response = await download(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.content == synthetic_xlsx
    assert response.headers['content-disposition'].startswith(
        'attachment; filename="batch 7.xlsx"'
    )


async def test_the_uploaded_sheet_downloads_after_a_job_that_wrote_nothing(
    services, synthetic_xlsx
):
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx
    services.inputs = []  # with an update, its reading failed: not this sheet
    put_status(services, phase='failed', error='provider down')

    response = await download(services)

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.content == synthetic_xlsx


async def test_no_download_while_a_first_job_is_reserved(services, synthetic_xlsx):
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx
    put_status(services, phase='starting')

    response = await download(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()['detail'] == 'the updates are being read; wait for it'


async def test_another_collections_job_is_refused(services, synthetic_xlsx):
    """The sheet files are upload-level: another collection's job has
    replaced this one's, and the uploaded sheet would hide that."""
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx
    put_final(services, synthetic_xlsx + b'x', collection='other')

    response = await download(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert "another draft's job" in response.json()['detail']


async def test_no_download_before_the_first_reading(services, synthetic_xlsx):
    # an update said, no job has read it yet: the uploaded sheet is not it
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx

    response = await download(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'not read yet' in response.json()['detail']


async def test_no_sheet_uploaded(services):
    services.inputs = []

    response = await download(services)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert 'this draft has no Excel' in response.json()['detail']


# --- original sheet ---------------------------------------------------------------


async def test_the_original_downloads_under_the_uploaded_files_name(
    services, synthetic_xlsx
):
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx
    services.description = 'KIT batch 7.xlsx'

    response = await get(services, 'original-sheet')

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.content == synthetic_xlsx
    assert response.headers['content-type'] == XLSX_CONTENT_TYPE
    assert response.headers['content-disposition'].startswith(
        'attachment; filename="KIT batch 7.xlsx"'
    )


@pytest.mark.parametrize('description', ['', 'a note someone typed in NOMAD'])
async def test_the_original_is_named_after_the_experiment_without_a_file_name(
    services, synthetic_xlsx, description
):
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx
    services.description = description

    response = await get(services, 'original-sheet')

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.headers['content-disposition'].startswith(
        'attachment; filename="batch 7 (original).xlsx"'
    )


async def test_the_original_downloads_whatever_the_job_did(services, synthetic_xlsx):
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx
    put_final(services, synthetic_xlsx + b'x', phase='interpreting')

    response = await get(services, 'original-sheet')

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.content == synthetic_xlsx


async def test_no_original_without_a_sheet(services):
    response = await get(services, 'original-sheet')

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert 'this draft has no Excel' in response.json()['detail']


async def test_no_download_while_a_recording_is_transcribed(services, synthetic_xlsx):
    put_final(services, synthetic_xlsx)
    services.inputs = [note('n1', 'speed 4000'), note('n2', None)]

    response = await download(services)

    assert response.status_code == HTTPStatus.CONFLICT
    assert 'not read yet' in response.json()['detail']


async def test_the_uploaded_sheet_is_there_after_a_first_job_failed(
    services, synthetic_xlsx
):
    """Its notes deleted since: nothing is left to read into the sheet."""
    services.writer.files[ORIGINAL_FILE] = synthetic_xlsx
    put_status(services, phase='failed', error='provider down')
    services.inputs = [note('n1', 'speed 4000')]
    assert 'not read yet' in (await download(services)).json()['detail']

    services.inputs = []
    assert (await download(services)).content == synthetic_xlsx


async def test_the_list_names_the_status_it_decided_with(services, synthetic_xlsx):
    assert (await get(services, 'inputs')).json()['status_at'] is None
    put_final(services, synthetic_xlsx)
    status = json.loads(services.writer.files[STATUS_FILE])
    assert (await get(services, 'inputs')).json()['status_at'] == status['updated_at']
