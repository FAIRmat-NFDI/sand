"""services.voice: the speech server's call and what comes back."""

import httpx
import pytest

from sand.services import voice as voice_module
from sand.services.voice import Voice, VoiceError, configured, request, speak

VOICE = Voice('http://speech/v1/', 'kokoro', 'af_heart', '')


def test_the_call_is_the_openai_speech_api_with_the_key_only_when_set():
    url, body, headers = request(VOICE, 'Step 2, rotation speed: 3000 rpm.')
    assert url == 'http://speech/v1/audio/speech'
    assert body == {
        'model': 'kokoro',
        'input': 'Step 2, rotation speed: 3000 rpm.',
        'voice': 'af_heart',
        'response_format': 'mp3',
    }
    assert headers == {}
    _, _, with_key = request(Voice('http://speech/v1', 'm', 'v', 'k'), 'x')
    assert with_key == {'Authorization': 'Bearer k'}


def test_available_needs_a_url_a_model_and_a_speaker():
    assert VOICE.available
    assert not Voice('', 'kokoro', 'af_heart', '').available
    assert not Voice('http://speech/v1', 'kokoro', '', '').available


class Settings:
    voice_url = 'http://speech/v1'
    voice_model = 'kokoro'
    voice_name = 'af_heart'
    voice_api_key = ''


def test_the_key_falls_back_to_the_environment(monkeypatch):
    monkeypatch.setenv('SAND_VOICE_KEY', 'from-env')
    assert configured(Settings()).api_key == 'from-env'
    with_key = Settings()
    with_key.voice_api_key = 'set'
    assert configured(with_key).api_key == 'set'


@pytest.mark.asyncio
async def test_the_clip_comes_back_as_it_was_sent():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((str(req.url), req.read()))
        return httpx.Response(
            200, content=b'ID3clip', headers={'content-type': 'audio/mpeg'}
        )

    clip = await speak(VOICE, 'hello', transport=httpx.MockTransport(handler))
    assert clip == b'ID3clip'
    assert seen[0][0] == 'http://speech/v1/audio/speech'
    assert b'"input":"hello"' in seen[0][1].replace(b' ', b'')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('answer', 'said'),
    [
        (httpx.Response(500), 'answered 500'),
        (httpx.Response(200, content=b''), 'no clip'),
        (httpx.ConnectError('down'), 'not reachable'),
    ],
)
async def test_a_failing_server_is_a_voice_error(answer, said):
    def handler(req: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    with pytest.raises(VoiceError, match=said):
        await speak(VOICE, 'hello', transport=httpx.MockTransport(handler))


def test_the_clip_type_matches_the_format():
    assert voice_module.FORMAT == 'mp3'
    assert voice_module.MEDIA_TYPE == 'audio/mpeg'
