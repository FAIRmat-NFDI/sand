from datetime import datetime, timezone

from sand.rules.final_sheet import busy, not_ready
from sand.rules.job_status import failed, starting

OURS = 'collection-1'
TEXTS = {'n1': 'speed 4000'}


def reserved(collection=OURS):
    return starting(collection, [], datetime.now(timezone.utc))


def test_no_sheet_while_a_job_runs_or_anothers_wrote_it():
    assert busy(None, OURS) is None
    assert 'being read' in busy(reserved(), OURS)
    assert "another sheet's job" in busy(reserved('collection-2'), OURS)
    assert busy(failed(reserved(), 'provider down'), OURS) is None


def test_without_a_completed_job_the_uploaded_sheet_while_no_note_waits():
    for status in (None, failed(reserved(), 'provider down')):
        assert not_ready(status, {}, final_stored=False) is None
        assert 'not read yet' in not_ready(status, TEXTS, final_stored=False)


def test_a_failed_job_after_one_that_wrote_vouches_for_no_sheet():
    status = failed(reserved(), 'provider down')
    assert 'did not complete' in not_ready(status, {}, final_stored=True)


def test_a_completed_job_gives_its_sheet_once_every_edit_is_decided():
    report = {'entry_id': 'n1', 'text': 'speed 4000', 'ready': [{'key': 'k1'}]}
    status = {'phase': 'completed', 'inputs': [report]}
    assert 'decide every edit' in not_ready(status, TEXTS, final_stored=True)
    report['confirmed'] = ['k1']
    assert not_ready(status, TEXTS, final_stored=True) is None
