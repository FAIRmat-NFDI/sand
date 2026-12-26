"""What was said to the lab view's assistant, read by a language model.

The model only names the request (show a step, read a column, ...) from
a fixed list; the page checks it against the sheet and answers from the
sheet itself, so no value ever comes from the model. The model is any
server that speaks the OpenAI chat API (the lab's hosted one, or a
commercial one while developing): nothing provider-specific here.
"""

import json
import time
from dataclasses import dataclass
from http import HTTPStatus

import httpx

PROMPT_VERSION = 'v2'
TIMEOUT_S = 8.0  # the user waits for the answer

ACTIONS = ('step', 'next', 'previous')
QUERIES = ('column', 'empty', 'step', 'samples', 'where')

PROMPT = """You read what a lab worker said to "sand", a voice assistant that shows one step of an experiment sheet at a time. The words come from a speech transcriber and can be wrong ("step six of meeting" for "annealing", "spin coding" for "spin coating", "solvent wine" for "solvent one", "hi son" for "hi sand").

The sheet's steps and their columns:
{sheet}

The step on the screen now: {shown}

Return JSON: {{"for_sand": true|false, "complete": true|false, "requests": [...]}}. Each request is one of:
  {{"kind": "action", "action": "step", "step": N}}        show step N (Experiment Info is step 0; "the first step" is step 1)
  {{"kind": "action", "action": "next"}}                   the step after the one on the screen
  {{"kind": "action", "action": "previous"}}
  {{"kind": "query", "query": "column", "step": N, "column": "<a column of that step, exactly as listed>"}}
  {{"kind": "query", "query": "empty", "step": N}}         which columns of step N are empty, missing, not filled
  {{"kind": "query", "query": "step", "step": N}}          what step N is or holds: its fields, its values ("what fields are there in step N", "what is in step N")
  {{"kind": "query", "query": "samples"}}                  how many samples there are
  {{"kind": "query", "query": "where"}}                    which step is on the screen
  {{"kind": "unknown"}}                                    asked of sand, but none of these

Rules:
- A step may be named by its number or by its type. When both are said and disagree, trust the number.
- A question that names no step is about the step on the screen.
- Usually one request. Two only when two things were asked ("go to step 5 and tell me what is empty").
- "complete": false when the words stop in the middle of a request ("what is the", "can you go to"): more will follow. Then "requests" is what they ask so far, or empty.
- Dictation of values ("the rotation speed is 4000 for all samples"), or talk to someone else ("hey Sam, pass me the pipette"), is not for sand: "for_sand": false and no requests. Words that ask to change the sheet are dictation too.
- {called}

Said: {said}"""  # noqa: E501

CALLED = 'Sand was called by name before these words.'
NOT_CALLED = (
    'Sand was not clearly called by name. Its name is often heard as "Sam", '
    '"San", "son" or "sun": words that ask for a step or a column of this '
    'sheet were said to sand, whatever the name; anything else was not.'
)


class ReaderError(Exception):
    """The model could not be asked, or did not answer in time."""


@dataclass(frozen=True)
class Reader:
    url: str  # the server's base, as the OpenAI client takes it
    model: str
    api_key: str

    @property
    def available(self) -> bool:
        return bool(self.url and self.model)


def sheet_text(steps: list[dict]) -> str:
    lines = []
    for step in steps:
        sub = f' ({", ".join(step["sub"])})' if step.get('sub') else ''
        columns = '; '.join(step.get('columns', []))
        lines.append(f'step {step["position"]}: {step["title"]}{sub}: {columns}')
    return '\n'.join(lines)


def prompt(said: str, steps: list[dict], shown: int, *, called: bool) -> str:
    return PROMPT.format(
        sheet=sheet_text(steps),
        shown='Experiment Info (step 0)' if shown == 0 else f'step {shown}',
        called=CALLED if called else NOT_CALLED,
        said=said,
    )


def _request(raw: object) -> dict | None:
    """One request in the list's shape, or None: the model's JSON is
    never trusted to be it."""
    if not isinstance(raw, dict):
        return None
    step = raw.get('step')
    # 5.0 and "5" are a 5 too
    if isinstance(step, float) and step.is_integer():
        step = int(step)
    elif isinstance(step, str) and step.isdecimal():
        step = int(step)
    has_step = isinstance(step, int) and not isinstance(step, bool) and step >= 0
    kind = raw.get('kind')
    if kind == 'action' and raw.get('action') in ACTIONS:
        if raw['action'] == 'step':
            return {'kind': kind, 'action': 'step', 'step': step} if has_step else None
        return {'kind': kind, 'action': raw['action']}
    if kind == 'query' and raw.get('query') in QUERIES:
        request = {'kind': kind, 'query': raw['query']}
        if has_step:
            request['step'] = step
        if raw['query'] == 'column':
            if not isinstance(raw.get('column'), str) or not raw['column'].strip():
                return None
            request['column'] = raw['column'].strip()
        return request
    return {'kind': 'unknown'} if kind == 'unknown' else None


def checked(answer: object) -> dict:
    """The model's answer in the shape the page gets; what does not fit
    is dropped, a request of no known shape is 'unknown'."""
    if not isinstance(answer, dict):
        return {'for_sand': False, 'complete': True, 'requests': []}
    for_sand = answer.get('for_sand') is True
    raw = answer.get('requests')
    if not for_sand or not isinstance(raw, list):
        raw = []
    return {
        'for_sand': for_sand,
        'complete': answer.get('complete') is not False,
        'requests': [_request(r) or {'kind': 'unknown'} for r in raw],
    }


def _json(text: str) -> object:
    """The JSON object in the model's text: some servers wrap it in a
    code fence or a sentence."""
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end < start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except ValueError:
        return None


async def read(  # noqa: PLR0913
    reader: Reader,
    said: str,
    steps: list[dict],
    shown: int,
    *,
    called: bool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    """→ {for_sand, complete, requests, seconds}. `transport`: tests."""
    body = {
        'model': reader.model,
        'messages': [
            {'role': 'user', 'content': prompt(said, steps, shown, called=called)}
        ],
        'temperature': 0,
        'response_format': {'type': 'json_object'},
    }
    headers = {'Authorization': f'Bearer {reader.api_key}'} if reader.api_key else {}
    start = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_S, transport=transport) as client:
            response = await client.post(
                f'{reader.url.rstrip("/")}/chat/completions', json=body, headers=headers
            )
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ReaderError(f'the model is not reachable: {exc!r}') from exc
    if response.status_code != HTTPStatus.OK:
        raise ReaderError(f'the model answered {response.status_code}')
    try:
        text = response.json()['choices'][0]['message']['content'] or ''
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ReaderError('the model gave no answer') from exc
    if not isinstance(text, str):
        raise ReaderError('the model gave no text')
    return {**checked(_json(text)), 'seconds': round(time.monotonic() - start, 2)}
