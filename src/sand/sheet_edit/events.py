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
    return path.startswith(_PREFIX) and path.endswith('.json')


def _event(name: str, kind: str, at: datetime, fields: dict) -> Event:
    return (
        f'{_PREFIX}{name}.json',
        {'version': VERSION, 'kind': kind, 'at': at.isoformat(), **fields},
    )


def decision_event(kind: str, by: str, at: datetime, **fields) -> Event:
    """A user's decision: 'round', 'confirm_all' or 'reset'."""
    stamp = at.strftime('%Y%m%dT%H%M%S%f')
    return _event(
        f'{kind}-{stamp}-{uuid.uuid4().hex[:8]}', kind, at, {'by': by, **fields}
    )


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
    """One input as a job read it: what the page showed, with what the
    status leaves out (each edit's notes and doubts, what was not
    settled, refused or dropped). Named by job and input: a retried
    activity writes the same file again."""
    interpretation = step.interpretation
    ready = [
        {
            **edit,
            'notes': list(interpretation.ready[edit['key']].notes),
            'doubts': list(interpretation.ready[edit['key']].doubts),
        }
        for edit in report['ready']
    ]
    found = coverage(step.text, interpretation.proposal, interpretation.catalog)
    job = uuid.uuid5(uuid.NAMESPACE_URL, job_id).hex[:16]
    return _event(
        f'read-{job}-{report["input"]}',
        'read',
        at,
        {
            'job_id': job_id,
            'user_id': user_id,
            'model': model,
            'prompt_version': prompt_version,
            **report,
            'ready': ready,
            'unresolved_items': [
                item.model_dump(mode='json')
                for item in interpretation.proposal.unresolved
            ],
            'refused_edits': [
                {'said': r.edit.said, 'reasons': list(r.reasons)}
                for r in interpretation.results
                if isinstance(r, Refused)
            ],
            'dropped': list(found.not_applied),
        },
    )
