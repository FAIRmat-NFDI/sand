"""The user's batch sheets in NOMAD, against a fake NOMAD."""

from http import HTTPStatus

import pytest
from nomad_fakes import FakeServices, api, nomad_down

from sand.services.sending import BatchSummary

pytestmark = pytest.mark.asyncio


async def test_the_batches_in_nomad_are_listed():
    services = FakeServices()
    services.batches = [
        BatchSummary(
            'up-a',
            'e-a',
            'KIT_S_20260914_B1_0',
            '2026-09-14T10:00:00',
            False,
            43,
            'read',
            'Stability series',
        ),
        BatchSummary('up-b', 'e-b', 'KIT_S_20260802_B2_0', None, True, None, 'failed'),
    ]

    async with api(services) as client:
        response = await client.get('/api/batches')

    assert response.status_code == HTTPStatus.OK, response.text
    assert response.json()['batches'] == [
        {
            'upload_id': 'up-a',
            'entry_id': 'e-a',
            'name': 'KIT_S_20260914_B1_0',
            'created': '2026-09-14T10:00:00',
            'published': False,
            'samples': 43,
            'state': 'read',
            'upload_url': 'http://nomad/up-a',
            'project': 'Stability series',
        },
        {
            'upload_id': 'up-b',
            'entry_id': 'e-b',
            'name': 'KIT_S_20260802_B2_0',
            'created': None,
            'published': True,
            'samples': None,
            'state': 'failed',
            'upload_url': 'http://nomad/up-b',
            'project': '',
        },
    ]


async def test_nomad_down_is_said():
    services = FakeServices()

    async def down(client):
        raise nomad_down('list_batches')

    services.list_batches = down

    async with api(services) as client:
        response = await client.get('/api/batches')

    assert response.status_code == HTTPStatus.BAD_GATEWAY
