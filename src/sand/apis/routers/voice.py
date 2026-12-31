"""The lab view's spoken replies: a line of text as an audio clip."""

import logging

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from sand.services.voice import MAX_CHARS, MEDIA_TYPE, VoiceError, speak

router = APIRouter()
logger = logging.getLogger(__name__)


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_CHARS)


@router.post('/voice/speak')
async def speak_text(body: SpeakRequest, request: Request) -> Response:
    """The text spoken by sand's voice (`services.voice`), as the clip the
    page plays."""
    voice = request.app.state.voice
    if not voice.available:
        raise HTTPException(status_code=503, detail='sand has no voice')
    try:
        clip = await speak(voice, body.text)
    except VoiceError as exc:
        logger.warning('voice: %s', exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return Response(content=clip, media_type=MEDIA_TYPE)
