"""Sand's voice: the lab view's spoken replies, made by a speech model on
any server with the OpenAI speech API (`/audio/speech`; Kokoro-FastAPI
in the lab). The page asks sand for the clip and plays it."""

import os
from dataclasses import dataclass
from http import HTTPStatus

import httpx

TIMEOUT_S = 10.0  # the user waits for the clip; a reply is a few lines
# a reply the voice makes within TIMEOUT_S on a CPU (about 40 s of speech)
MAX_CHARS = 500
FORMAT = 'mp3'
MEDIA_TYPE = {'mp3': 'audio/mpeg', 'wav': 'audio/wav', 'opus': 'audio/ogg'}[FORMAT]


class VoiceError(Exception):
    """The speech server could not be asked, or gave no clip."""


@dataclass(frozen=True)
class Voice:
    url: str  # the server's base, as the OpenAI client takes it
    model: str
    voice: str  # the speaker, e.g. Kokoro's af_heart
    api_key: str

    @property
    def available(self) -> bool:
        return bool(self.url and self.model and self.voice)


def configured(settings) -> Voice:
    """The voice of sand's settings (apis/__init__.py): the key falls back
    to the SAND_VOICE_KEY environment variable."""
    return Voice(
        url=settings.voice_url,
        model=settings.voice_model,
        voice=settings.voice_name,
        api_key=settings.voice_api_key or os.environ.get('SAND_VOICE_KEY', ''),
    )


def request(voice: Voice, text: str) -> tuple[str, dict, dict]:
    """The call as the OpenAI speech API takes it: (url, body, headers)."""
    body = {
        'model': voice.model,
        'input': text,
        'voice': voice.voice,
        'response_format': FORMAT,
    }
    headers = {'Authorization': f'Bearer {voice.api_key}'} if voice.api_key else {}
    return f'{voice.url.rstrip("/")}/audio/speech', body, headers


async def speak(
    voice: Voice,
    text: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = TIMEOUT_S,
) -> bytes:
    """The text as an audio clip (FORMAT). `transport`: tests."""
    url, body, headers = request(voice, text)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
            response = await client.post(url, json=body, headers=headers)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise VoiceError(f'the voice is not reachable: {exc!r}') from exc
    status = response.status_code
    if status != HTTPStatus.OK:
        raise VoiceError(f'the voice answered {status}')
    audio = response.headers.get('content-type', '').startswith('audio/')
    if not audio or not response.content:
        raise VoiceError('the voice gave no clip')
    return response.content
