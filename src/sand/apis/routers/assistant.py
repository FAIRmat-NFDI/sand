"""The lab view's assistant: what was said, read by the language model."""

import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from sand.services.assistant_reader import ReaderError, read

router = APIRouter()
logger = logging.getLogger(__name__)


class StepOutline(BaseModel):
    position: int
    title: str = Field(max_length=200)
    sub: list[str] = Field(default_factory=list, max_length=10)
    columns: list[str] = Field(default_factory=list, max_length=200)


class ReadRequest(BaseModel):
    said: str = Field(min_length=1, max_length=2000)
    shown: int  # the position of the step on the screen
    called: bool  # sand's name was heard before the words
    # the request answered just before, when these words came without a call
    before: str = Field(default='', max_length=2000)
    steps: list[StepOutline] = Field(max_length=200)  # the sheet, without its values


class ReadResponse(BaseModel):
    for_sand: bool
    complete: bool  # false: the words stop in the middle of a request
    # the part of the words that is the request; '' = all of them, null =
    # a part the model named that is not in them
    said: str | None
    requests: list[dict]
    proposals: list[dict]  # values said for the sheet (sheet_edit/propose.py)
    unsure: list[dict]  # values the model could not place
    seconds: float


@router.post('/assistant/read', response_model=ReadResponse)
async def read_request(body: ReadRequest, request: Request) -> ReadResponse:
    """Names the requests in the words (`services.assistant_reader`).
    The page checks them against the sheet and answers from it."""
    reader = request.app.state.assistant_reader
    if not reader.available:
        raise HTTPException(status_code=503, detail='the assistant has no model')
    steps = [step.model_dump() for step in body.steps]
    try:
        answer = await read(
            reader,
            body.said,
            steps,
            body.shown,
            called=body.called,
            before=body.before,
        )
    except ReaderError as exc:
        logger.warning('assistant: %s', exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ReadResponse(**answer)
