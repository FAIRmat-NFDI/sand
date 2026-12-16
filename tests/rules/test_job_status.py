from datetime import datetime, timedelta, timezone

from status_shape import check_status

from sand.rules.job_status import (
    STALE_JOB_S,
    failed,
    is_of,
    job_running,
    starting,
    still_ours,
    stopped_as_failed,
)


def test_a_reservation_counts_as_a_running_job():
    reserved = starting('collection-1', [], datetime.now(timezone.utc))
    assert job_running(reserved)
    assert stopped_as_failed(reserved) is reserved


def test_a_job_silent_for_too_long_is_shown_as_failed():
    silent = datetime.now(timezone.utc) - timedelta(seconds=STALE_JOB_S + 1)
    stuck = {
        'phase': 'interpreting',
        'asking': 2,
        'updated_at': silent.isoformat(),
        'inputs': [],
    }
    assert not job_running(stuck)
    shown = stopped_as_failed(stuck)
    assert (shown['phase'], shown['stale'], shown['inputs']) == ('failed', True, [])
    assert 'asking' not in shown


def test_an_ended_job_is_left_as_it_is():
    for phase in ('completed', 'failed'):
        ended = {'phase': phase}
        assert not job_running(ended)
        assert stopped_as_failed(ended) is ended


def test_a_reservation_that_could_not_start_is_a_failed_status():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    released = failed(starting('collection-1', [], now), 'temporal unreachable')
    check_status(released)
    assert not job_running(released)


def test_a_status_is_its_own_collections():
    reserved = starting('collection-1', [], datetime.now(timezone.utc))
    assert is_of(reserved, 'collection-1')
    assert not is_of(reserved, 'collection-2')
    assert not is_of(None, 'collection-1')


def test_a_job_replaces_its_own_reservation_not_a_newer_one():
    start = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    ours = {'job_id': 'job-1', 'started_at': start.isoformat()}
    before = starting('collection-1', [], start - timedelta(seconds=1))
    after = starting('collection-1', [], start + timedelta(seconds=1))
    assert still_ours(None, ours)
    assert still_ours({'job_id': 'job-1'}, ours)
    assert still_ours(before, ours)
    assert not still_ours(after, ours)
    assert not still_ours({'job_id': 'job-2'}, ours)
