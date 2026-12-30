"""POST /voice/speak: a line of text as the clip the page plays."""

from http import HTTPStatus

import pytest
from nomad_fakes import FakeServices, api

from sand.apis.routers import voice as voice_router
from sand.services.voice import Voice, VoiceError

pytestmark = pytest.mark.asyncio

VOICE = Voice('http://speech/v1', 'kokoro', 'af_heart', '')


def client(voice: Voice):
    made = api(FakeServices())
    made._transport.app.state.voice = voice
    return made


async def test_the_text_comes_back_spoken(monkeypatch):
    asked = []

    async def speak(voice, text):
        asked.append((voice.voice, text))
        return b'ID3clip'

    monkeypatch.setattr(voice_router, 'speak', speak)
    async with client(VOICE) as http:
        response = await http.post(
            '/api/voice/speak', json={'text': 'Step 2, rotation speed: 3000 rpm.'}
        )
    assert response.status_code == HTTPStatus.OK
    assert response.headers['content-type'] == 'audio/mpeg'
    assert response.content == b'ID3clip'
    assert asked == [('af_heart', 'Step 2, rotation speed: 3000 rpm.')]


async def test_no_voice_or_a_failing_one_is_said(monkeypatch):
    async with client(Voice('', 'kokoro', 'af_heart', '')) as http:
        response = await http.post('/api/voice/speak', json={'text': 'hello'})
    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.json()['detail'] == 'sand has no voice'

    async def speak(voice, text):
        raise VoiceError('the voice answered 500')

    monkeypatch.setattr(voice_router, 'speak', speak)
    async with client(VOICE) as http:
        response = await http.post('/api/voice/speak', json={'text': 'hello'})
    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()['detail'] == 'the voice answered 500'


async def test_an_empty_or_overlong_text_is_refused_before_the_voice_is_asked():
    async with client(VOICE) as http:
        empty = await http.post('/api/voice/speak', json={'text': ''})
        long = await http.post('/api/voice/speak', json={'text': 'x' * 2001})
    assert empty.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert long.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
