"""The user's batch sheets in NOMAD, against a fake NOMAD."""

from http import HTTPStatus

import pytest
from nomad_fakes import FakeVoice, api

from sand.services.voice_eln import BatchSummary

pytestmark = pytest.mark.asyncio


async def test_the_batches_in_nomad_are_listed():
    voice = FakeVoice()
    voice.batches = [
        BatchSummary(
            'up-a', 'e-a', 'KIT_S_20260914_B1_0', '2026-09-14T10:00:00', False, 43
        ),
        BatchSummary('up-b', 'e-b', 'KIT_S_20260802_B2_0', None, True, 40),
    ]

    async with api(voice) as client:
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
            'upload_url': 'http://nomad/up-a',
        },
        {
            'upload_id': 'up-b',
            'entry_id': 'e-b',
            'name': 'KIT_S_20260802_B2_0',
            'created': None,
            'published': True,
            'samples': 40,
            'upload_url': 'http://nomad/up-b',
        },
    ]
