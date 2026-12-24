"""Live transcription relay: browser audio -> Deepgram -> transcript.

Protocol (client side):
  1. connect: the browser sends NOMAD's Authorization cookie with the
     handshake, which authenticates the socket;
  2. wait for {"type": "relay-ready"};
  3. send audio chunks as binary frames;
  4. send {"type": "relay-stop"} (or just close) - sand tells Deepgram to
     flush, relays the remaining final transcripts, then closes.
Deepgram's messages are forwarded verbatim; the client reads
channel.alternatives[0].transcript, is_final, speech_final and
UtteranceEnd.

        WebSocket #1            WebSocket #2
  browser ◀════════▶ sand backend ◀════════▶ api.deepgram.com
          browser_ws                 deepgram_ws

"""

import asyncio
import json
import logging
from contextlib import suppress
from http import HTTPStatus

import websockets
from fastapi import APIRouter, WebSocket

from sand.apis.deps import token_from_cookie
from sand.services.deepgram import deepgram_url

logger = logging.getLogger(__name__)
MAX_TERMS_SENT = 200  # more than any sheet sends; the rest is not read

router = APIRouter()

# How long to wait for Deepgram's remaining finals after CloseStream.
DRAIN_TIMEOUT_S = 10.0


async def _token_is_valid(app, token: str) -> bool:
    """One NOMAD auth call to not open the transcript to public"""
    if not token:
        return False
    collections = app.state.collections
    try:
        async with collections.build_client(token) as client:
            response = await client.get('/users/me')
    except Exception:
        return False
    return response.status_code == HTTPStatus.OK


# browser ──▶ Deepgram
async def _pump_client_audio(browser_ws: WebSocket, deepgram_ws) -> None:
    """Forward binary frames until the client stops or disconnects, then
    ask Deepgram to flush its final results."""
    while True:
        message = await browser_ws.receive()
        if message.get('type') == 'websocket.disconnect':
            break
        if message.get('bytes'):
            await deepgram_ws.send(message['bytes'])
            continue
        if message.get('text'):
            try:
                control = json.loads(message['text'])
            except ValueError:
                continue
            # the browser tells sand to stop -> tell Deepgram to flush
            if control.get('type') == 'relay-stop':
                break
    await deepgram_ws.send(json.dumps({'type': 'CloseStream'}))


# Deepgram ──▶ browser
async def _pump_transcripts(deepgram_ws, browser_ws: WebSocket) -> None:
    """Forward Deepgram's JSON messages until it closes (it
    closes itself after CloseStream once all finals are delivered)."""
    async for message in deepgram_ws:
        if isinstance(message, str):
            await browser_ws.send_text(message)


@router.websocket('/live-transcript')
async def live_transcript(browser_ws: WebSocket) -> None:
    app = browser_ws.app
    await browser_ws.accept()

    api_key = app.state.deepgram_api_key
    if not api_key:
        await browser_ws.close(code=4503, reason='live transcription not configured')
        return

    token = token_from_cookie(browser_ws.cookies)
    if not await _token_is_valid(app, token):
        await browser_ws.close(code=4401, reason='invalid NOMAD token')
        return

    # the sheet's own words, sent by the page (`term`, repeated)
    sheet_terms = browser_ws.query_params.getlist('term')[:MAX_TERMS_SENT]
    url = deepgram_url(
        app.state.deepgram_model, app.state.deepgram_keyterms, sheet_terms
    )
    try:
        deepgram_ws = await websockets.connect(
            url, additional_headers={'Authorization': f'Token {api_key}'}
        )
    except Exception as exc:
        # a refused key term list ends here too: say what Deepgram said
        logger.warning('live transcript: could not connect to Deepgram: %r', exc)
        await browser_ws.close(code=1011, reason='could not reach Deepgram')
        return

    # From here on the paid Deepgram socket is open: every await (the
    # ready-send included) can raise on a browser disconnect, so it all
    # runs inside the scope whose finally closes both sockets.
    up = down = None
    try:
        # sand tells the browser it is ready to relay audio
        await browser_ws.send_text(json.dumps({'type': 'relay-ready'}))
        up = asyncio.create_task(_pump_client_audio(browser_ws, deepgram_ws))
        down = asyncio.create_task(_pump_transcripts(deepgram_ws, browser_ws))
        await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
        if up.done() and not down.done():
            # client finished: drain Deepgram's remaining finals
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(down, timeout=DRAIN_TIMEOUT_S)
    finally:
        if up is not None:
            up.cancel()
        if down is not None:
            down.cancel()
        with suppress(Exception):
            await deepgram_ws.close()
        with suppress(Exception):
            await browser_ws.close()
