"""The keeper of a sheet's files in its upload."""

import json

import pytest
from nomad_fakes import UPLOAD, FakeWriter

from sand.sheet_edit.session import (
    CACHE_FILE,
    CHANGELOG_FILE,
    CONFIRMATIONS_FILE,
    FINAL_FILE,
    ORIGINAL_FILE,
    REJECTIONS_FILE,
    STATUS_FILE,
    job_cache_file,
)
from sand.sheet_store import NotStored, SheetStore

pytestmark = pytest.mark.asyncio


def store(writer: FakeWriter) -> SheetStore:
    return SheetStore(writer, None, UPLOAD)


async def test_a_file_that_is_not_there_reads_as_none_or_empty():
    files = store(FakeWriter())

    assert await files.original() is None
    assert await files.final() is None
    assert await files.status() is None
    assert await files.shared_cache() is None
    assert await files.job_cache('job-1') is None
    assert await files.confirmations() == {}
    assert await files.rejections() == {}


async def test_each_file_is_read_from_its_place():
    writer = FakeWriter(
        files={
            ORIGINAL_FILE: b'ORIGINAL',
            FINAL_FILE: b'FINAL',
            STATUS_FILE: b'{"phase": "completed"}',
            CACHE_FILE: b'{"proposals": {}}',
            job_cache_file('job-1'): b'{"proposals": {"k": 1}}',
            CONFIRMATIONS_FILE: b'{"k1": {"by": "user"}}',
            REJECTIONS_FILE: b'{}',
        }
    )
    files = store(writer)

    assert await files.original() == b'ORIGINAL'
    assert await files.final() == b'FINAL'
    assert await files.status() == {'phase': 'completed'}
    assert await files.shared_cache() == {'proposals': {}}
    assert await files.job_cache('job-1') == {'proposals': {'k': 1}}
    assert await files.confirmations() == {'k1': {'by': 'user'}}
    assert await files.rejections() == {}


@pytest.mark.parametrize('name', [CONFIRMATIONS_FILE, REJECTIONS_FILE])
async def test_a_damaged_decision_file_is_not_read_as_none(name):
    files = store(FakeWriter(files={name: b'not json'}))
    read = files.confirmations if name == CONFIRMATIONS_FILE else files.rejections

    with pytest.raises(ValueError, match='not JSON'):
        await read()


async def test_files_written_together_go_in_one_request():
    writer = FakeWriter(writes_allowed=1)

    await store(writer).write(
        final=b'FINAL',
        changelog='{"entries": []}',
        status={'phase': 'completed'},
        shared_cache={'proposals': {}},
        job_cache=('job-1', {'proposals': {'k': 1}}),
        check=True,
    )

    assert writer.files[FINAL_FILE] == b'FINAL'
    assert set(writer.files) == {
        FINAL_FILE,
        CHANGELOG_FILE,
        STATUS_FILE,
        CACHE_FILE,
        job_cache_file('job-1'),
    }
    assert json.loads(writer.files[STATUS_FILE]) == {'phase': 'completed'}
    assert writer.types[FINAL_FILE].endswith('spreadsheetml.sheet')


async def test_only_the_files_given_are_written():
    writer = FakeWriter(files={FINAL_FILE: b'FINAL'})

    await store(writer).write(status={'phase': 'failed'})

    assert set(writer.files) == {FINAL_FILE, STATUS_FILE}
    assert writer.files[FINAL_FILE] == b'FINAL'


async def test_a_file_nomad_did_not_store_is_told():
    class Forgetful(FakeWriter):
        async def upload_raw_files(self, client, upload_id, files, directory=''):
            pass

    files = store(Forgetful())

    await files.write(status={'phase': 'completed'})  # not asked to check
    with pytest.raises(NotStored, match=STATUS_FILE):
        await files.write(status={'phase': 'completed'}, check=True)


async def test_the_cache_files_of_other_jobs():
    other = job_cache_file('job-2')
    writer = FakeWriter(
        files={
            CACHE_FILE: b'{}',
            STATUS_FILE: b'{}',
            job_cache_file('job-1'): b'{}',
            other: b'{"proposals": {"k": {"job": "job-2"}}}',
        }
    )
    files = store(writer)

    assert await files.other_job_caches('job-1') == [other]
    assert await files.cache_at(other) == {'proposals': {'k': {'job': 'job-2'}}}
    await files.delete_cache(other)
    await files.delete_job_cache('job-1')
    assert set(writer.files) == {CACHE_FILE, STATUS_FILE}
