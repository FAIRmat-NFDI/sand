"""GET /input-collections against a fake NOMAD."""

from http import HTTPStatus

import httpx
import pytest
from nomad_fakes import FakeServices, api

from sand.services.input_collections import InputCollectionSummary
from sand.services.nomad_api import NomadAPIError
from sand.services.sending import SentBatch

pytestmark = pytest.mark.asyncio


async def listed(services):
    async with api(services) as client:
        response = await client.get('/api/input-collections')
    assert response.status_code == HTTPStatus.OK, response.text
    return response.json()['input_collections']


async def test_the_list_says_when_each_sheet_was_made():
    services = FakeServices(
        collections=[
            InputCollectionSummary(
                'upload-1', 'e-1', 'Batch 7', '2026-11-02T09:30:00+00:00'
            ),
            InputCollectionSummary('upload-0', 'e-0', 'older', None),
        ]
    )

    assert [(c['name'], c['created']) for c in await listed(services)] == [
        ('Batch 7', '2026-11-02T09:30:00+00:00'),
        ('older', None),
    ]


async def test_the_list_says_which_sheets_were_sent():
    services = FakeServices(
        collections=[
            InputCollectionSummary('upload-1', 'e-1', 'draft', None),
            InputCollectionSummary('upload-0', 'e-0', 'sent one', None),
        ],
        sent_list={'e-0': SentBatch('batch-up', 'batch-entry', 'KIT_S_20250802_B2_0')},
    )

    [draft, sent] = await listed(services)

    assert draft['sent'] is None
    assert sent['sent'] == {
        'upload_id': 'batch-up',
        'entry_id': 'batch-entry',
        'upload_url': 'http://nomad/batch-up',
        'name': 'KIT_S_20250802_B2_0',
    }


@pytest.mark.parametrize(
    'error',
    [
        NomadAPIError(502, 'NOMAD is down', step='sent_sheets'),
        httpx.ReadTimeout('no answer'),
    ],
)
async def test_the_list_opens_when_the_sent_ones_cannot_be_read(monkeypatch, error):
    services = FakeServices(
        collections=[InputCollectionSummary('upload-1', 'e-1', 'draft', None)]
    )

    async def down(client):
        raise error

    monkeypatch.setattr(services, 'sent_sheets', down)

    [draft] = await listed(services)

    assert draft['sent'] is None
