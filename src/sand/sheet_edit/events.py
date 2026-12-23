"""The event log for the pilots' analysis (#270): one file per event in
`sheet_edit/`, never changed or removed. Each event is written in the
same request as a file the action writes anyway: no extra NOMAD run, and
no event without its change. The files hold the users' words."""

import uuid
from datetime import datetime

from sand.sheet_edit.apply import Step
from sand.sheet_edit.coverage import coverage
from sand.sheet_edit.ground import Refused

VERSION = 1
_PREFIX = 'sheet_edit/event-'

Event = tuple[str, dict]  # path, content


def is_event_file(path: str) -> bool:
    """For whatever reads the log (tests, the report script)."""
    return path.startswith(_PREFIX) and path.endswith('.json')


def _event(name: str, kind: str, at: datetime, fields: dict) -> Event:
    return (
        f'{_PREFIX}{name}.json',
        {'version': VERSION, 'kind': kind, 'at': at.isoformat(), **fields},
    )


def decision_event(kind: str, by: str, at: datetime, **fields) -> Event:
    """A user's decision: 'round', 'confirm_all' or 'reset'. Decisions
    a changed update makes lost (it is read again) are not logged: the
    next read shows them."""
    stamp = at.strftime('%Y%m%dT%H%M%S%f')
    return _event(
        f'{kind}-{stamp}-{uuid.uuid4().hex[:8]}', kind, at, {'by': by, **fields}
    )


def assistant_event(log: dict, *, input_id: str, user_id: str, at: datetime) -> Event:
    """What the lab view's assistant heard and did during one recording
    (the browser's log, sent with the recording): every utterance of the
    live transcript, every request with its parse and reply."""
    stamp = at.strftime('%Y%m%dT%H%M%S%f')
    return _event(
        f'assistant-{stamp}-{uuid.uuid4().hex[:8]}',
        'assistant',
        at,
        {
            'input': input_id,
            'user_id': user_id,
            'step_label': log.get('step_label', ''),
            'heard': log.get('heard', []),
            'requests': log.get('requests', []),
        },
    )


def _job(job_id: str) -> str:
    # Temporal's ids hold characters a file name should not
    return uuid.uuid5(uuid.NAMESPACE_URL, job_id).hex[:16]


def _detailed(report: dict, step: Step) -> dict:
    """The report with what the status leaves out: each edit's notes and
    doubts, what was not settled, refused or dropped."""
    interpretation = step.interpretation
    found = coverage(step.text, interpretation.proposal, interpretation.catalog)
    return {
        **report,
        'ready': [
            {
                **edit,
                'notes': list(interpretation.ready[edit['key']].notes),
                'doubts': list(interpretation.ready[edit['key']].doubts),
            }
            for edit in report.get('ready', [])
        ],
        'unresolved_items': [
            item.model_dump(mode='json') for item in interpretation.proposal.unresolved
        ],
        'refused_edits': [
            {'said': r.edit.said, 'reasons': list(r.reasons)}
            for r in interpretation.results
            if isinstance(r, Refused)
        ],
        'dropped': list(found.not_applied),
    }


def read_event(  # noqa: PLR0913
    report: dict,
    step: Step,
    *,
    job_id: str,
    user_id: str,
    model: str,
    prompt_version: str,
    at: datetime,
) -> Event:
    """One input the model was asked about, as the job read it. Named by
    job and input: a retried activity writes the same file again."""
    return _event(
        f'read-{_job(job_id)}-{report["input"]}',
        'read',
        at,
        {
            'job_id': job_id,
            'user_id': user_id,
            'model': model,
            'prompt_version': prompt_version,
            **_detailed(report, step),
        },
    )


def run_event(  # noqa: PLR0913
    reports: list[dict],
    steps: list[Step],
    *,
    job_id: str,
    user_id: str,
    model: str,
    prompt_version: str,
    at: datetime,
) -> Event:
    """A completed job: every input as the page shows it, cached ones too
    (a cached answer can be grounded again on a changed sheet, with new
    keys). `at`: when its edits were ready; decisions name the job."""
    return _event(
        f'run-{_job(job_id)}',
        'run',
        at,
        {
            'job_id': job_id,
            'user_id': user_id,
            'model': model,
            'prompt_version': prompt_version,
            'inputs': [
                _detailed(report, steps[report['input'] - 1])
                for report in reports
                if report['input'] <= len(steps)
            ],
        },
    )
