from datetime import datetime, timedelta, timezone

from sand.rules.job_status import (
    STALE_JOB_S,
    job_running,
    reservation,
    stopped_as_failed,
)


def test_a_reservation_counts_as_a_running_job():
    starting = reservation('collection-1', 'starting')
    assert job_running(starting)
    assert stopped_as_failed(starting) is starting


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
