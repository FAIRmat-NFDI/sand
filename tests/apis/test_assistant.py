"""POST /assistant/read: the lab view's words to the reader."""

from http import HTTPStatus

import pytest
from nomad_fakes import FakeServices, api

from sand.apis.routers import assistant
from sand.services.assistant_reader import Reader, ReaderError

pytestmark = pytest.mark.asyncio

BODY = {
    'said': 'go to step two',
    'shown': 0,
    'called': True,
    'steps': [
        {'position': 2, 'title': '2. Spin Coating', 'columns': ['Material name']}
    ],
}
GO = {'kind': 'action', 'action': 'step', 'step': 2}


def client(reader: Reader):
    made = api(FakeServices())
    made._transport.app.state.assistant_reader = reader
    return made


async def test_the_words_are_read_and_the_requests_returned(monkeypatch):
    asked = []

    answer = {
        'for_sand': True,
        'complete': True,
        'said': 'go to step two',
        'requests': [GO],
        'proposals': [],
        'unsure': [],
        'seconds': 0.4,
    }

    async def read(reader, said, steps, shown, **how):
        asked.append((said, steps[0]['title'], shown, how['called'], how['before']))
        return answer

    monkeypatch.setattr(assistant, 'read', read)
    async with client(Reader('http://model', 'm', '')) as http:
        response = await http.post('/api/assistant/read', json=BODY)
        after = {**BODY, 'called': False, 'before': 'what is empty'}
        await http.post('/api/assistant/read', json=after)
    assert response.status_code == HTTPStatus.OK
    assert response.json() == answer
    assert asked == [
        ('go to step two', '2. Spin Coating', 0, True, ''),
        ('go to step two', '2. Spin Coating', 0, False, 'what is empty'),
    ]


async def test_no_model_or_a_failing_one_is_said(monkeypatch):
    async with client(Reader('', '', '')) as http:
        off = await http.post('/api/assistant/read', json=BODY)
    assert off.status_code == HTTPStatus.SERVICE_UNAVAILABLE

    async def read(*args, **kwargs):
        raise ReaderError('the model answered 500')

    monkeypatch.setattr(assistant, 'read', read)
    async with client(Reader('http://model', 'm', '')) as http:
        failed = await http.post('/api/assistant/read', json=BODY)
        empty = await http.post('/api/assistant/read', json={**BODY, 'said': ''})
    assert failed.status_code == HTTPStatus.BAD_GATEWAY
    assert empty.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
