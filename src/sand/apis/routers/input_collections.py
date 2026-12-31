"""Every endpoint that needs a login, by topic. The topics do not import
each other: what two of them need is in `apis/shared`."""

from fastapi import APIRouter

from sand.apis.routers import (
    assistant,
    decisions,
    edit_job,
    feedback,
    inputs,
    send,
    sheet_content,
    sheets,
    voice,
)

router = APIRouter()
router.include_router(sheets.router)
router.include_router(inputs.router)
router.include_router(edit_job.router)
router.include_router(decisions.router)
router.include_router(sheet_content.router)
router.include_router(send.router)
router.include_router(feedback.router)
router.include_router(voice.router)
router.include_router(assistant.router)
