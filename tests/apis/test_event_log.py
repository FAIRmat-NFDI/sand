"""Each decision leaves an event (#270), written with the decision's own
file: no extra NOMAD run."""

import json
from http import HTTPStatus

import pytest
from test_confirm_all import put_confirmed, reset
from test_decide_in_rounds import confirm_all, put_rejected, round_, services  # noqa: F401

from sand.sheet_edit.events import is_event_file

pytestmark = pytest.mark.asyncio


def events(fake) -> list[dict]:
    return [
        json.loads(content)
        for name, content in fake.writer.files.items()
        if is_event_file(name)
    ]


async def test_a_round_logs_what_was_unticked_and_ticked_again(services):  # noqa: F811
    put_rejected(services, b1='n2')

    response = await round_(
        services,
        reject=[{'key': 'a2', 'reason': 'value', 'meant': ' 3000 '}],
        restore=['b1'],
    )

    assert response.status_code == HTTPStatus.OK, response.text
    (event,) = events(services)
    assert event['kind'] == 'round'
    # joined to the run that showed the edits
    assert event['job_id'] == 'job-0'
    assert event['by']
    assert event['rejected'] == [
        {'key': 'a2', 'input': 'n1', 'reason': 'value', 'meant': '3000'}
    ]
    assert event['restored'] == [{'key': 'b1', 'input': 'n2'}]


async def test_confirm_all_logs_the_edits_it_confirmed(services):  # noqa: F811
    response = await confirm_all(services, ['a1', 'a2', 'b1'])

    assert response.status_code == HTTPStatus.OK, response.text
    (event,) = events(services)
    assert event['kind'] == 'confirm_all'
    assert [c['key'] for c in event['confirmed']] == ['a1', 'a2', 'b1']


async def test_a_reset_logs_what_it_took_back(services):  # noqa: F811
    put_confirmed(services, a1='n1')
    put_rejected(services, b1='n2')

    assert (await reset(services)).status_code == HTTPStatus.NO_CONTENT
    (event,) = events(services)
    assert (event['kind'], event['confirmed'], event['rejected']) == (
        'reset',
        ['a1'],
        ['b1'],
    )


async def test_a_reset_of_nothing_logs_nothing(services):  # noqa: F811
    assert (await reset(services)).status_code == HTTPStatus.NO_CONTENT
    assert events(services) == []


async def test_two_events_never_share_a_file(services):  # noqa: F811
    await round_(services, reject=[{'key': 'a2'}])
    await round_(services, restore=['a2'])

    assert [e['kind'] for e in events(services)] == ['round', 'round']


async def test_a_reset_that_cannot_tell_who_changes_nothing(services, monkeypatch):  # noqa: F811
    from nomad_fakes import nomad_down

    from sand.apis.routers import decisions
    from sand.sheet_edit.session import CONFIRMATIONS_FILE

    put_confirmed(services, a1='n1')
    confirmations = services.writer.files[CONFIRMATIONS_FILE]

    async def down(client):
        raise nomad_down('users/me')

    monkeypatch.setattr(decisions, 'who_am_i', down)

    assert (await reset(services)).status_code != HTTPStatus.NO_CONTENT
    # the decisions stay, so a retry logs the reset
    assert services.writer.files[CONFIRMATIONS_FILE] == confirmations
    assert events(services) == []
