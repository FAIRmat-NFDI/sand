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

PROMPT_VERSION = 'v8'
TIMEOUT_S = 8.0  # for all tries together: the user waits for the answer
TRY_TIMEOUT_S = 4.0
TRIES = 3
SERVER_ERROR = 500

ACTIONS = ('step', 'next', 'previous')
QUERIES = ('column', 'empty', 'step', 'samples', 'where', 'which')
# why a request is none of the list: sand's line says which
WHYS = ('edit', 'outside', 'unclear')

# TODO: the misheard examples are one session's, with one transcriber. Not
# sure this is flexible; a better transcript may make them needless.
PROMPT = """You read what a lab worker said to "sand", a voice assistant that shows one step of an experiment sheet at a time. The words come from a speech transcriber and can be wrong ("step six of meeting" for "annealing", "spin coding" for "spin coating", "solvent wine" for "solvent one", "hi son" for "hi sand").

The sheet's steps and their columns:
{sheet}

The step on the screen now: {shown}

Return JSON: {{"for_sand": true|false, "complete": true|false, "said": "...", "requests": [...]}}. Each request is one of:
  {{"kind": "action", "action": "step", "step": N, "name": "<type of step N>"}}   show step N (Experiment Info is step 0; "the first step" is step 1)
  {{"kind": "action", "action": "next"}}                   the step after the one on the screen
  {{"kind": "action", "action": "previous"}}
  {{"kind": "query", "query": "column", "step": N, "name": "<type of step N>", "column": "<a column of that step, exactly as listed>"}}
  {{"kind": "query", "query": "empty", "step": N}}         which columns of step N are empty, missing, not filled
  {{"kind": "query", "query": "step", "step": N}}          what step N is or holds: its fields, its values ("what fields are there in step N", "what is in step N")
  {{"kind": "query", "query": "which", "step": N, "name": "<type of step N>", "column": "<a column of that step>", "value": "<value>"}}   which, or how many, samples have that value in the column ("which samples were annealed at 120", "how many samples have PbI2"); "value": null for the samples where the column is empty ("which samples have no thickness")
  {{"kind": "query", "query": "samples"}}                  how many samples there are in all
  {{"kind": "query", "query": "where"}}                    which step is on the screen
  {{"kind": "unknown", "why": "edit"}}                     asks sand to write or change a value in the sheet ("set the rotation speed to 4000", "change the material to silver")
  {{"kind": "unknown", "why": "outside"}}                  asks for something else sand cannot do or the sheet does not hold ("what is the weather", "start a timer", "compare it with the last batch")
  {{"kind": "unknown", "why": "unclear"}}                  said to sand, but the words make no request

Rules:
- "name": with every "step": N, the type of that step as the sheet lists it ("Spin Coating"), so the number can be checked against it.
- "samples": in a "column", "empty" or "step" request that is about certain samples, which ones. One or more of: {{"numbers": [4, 5]}} ("sample 4 and sample 5's temperature"), {{"ranges": [[4, 8]]}} ("samples 4 to 8"), {{"first": 3}}, {{"last": 2}}, {{"all": true}} ("for each sample", "sample by sample", "which sample has which"), {{"where": {{"step": N, "column": "<a column of step N>", "value": "<value>"}}}} for a group named by a value ("the 20 minute ones", "the samples with PbI2"; a group of the Experiment Info is step 0). Leave "samples" out when no samples are named: the answer is then for the column as a whole.
- "anchor": in a "column" request, when the user says which cell they mean by a value next to it and not by the column's number ("the volume of the acetone", "the thickness of the C60", "how long was the isopropanol cleaning"): {{"column": "<a column of that step that would hold that value, e.g. Solvent 1 name>", "value": "<the value as said>"}}. "column" is then any one of the numbered columns asked for ("Solvent 1 volume"): sand finds the number from the sheet. Leave it out when the column is named plainly.
- A step may be named by its number or by its type. When both are said and disagree, trust the number.
- A question that names no step is about the step on the screen.
- Usually one request. Two only when two things were asked ("go to step 5 and tell me what is empty").
- "complete": false when the words stop in the middle of a request ("what is the", "can you go to"): more will follow. Then "requests" is what they ask so far, or empty.
- Dictation of values ("the rotation speed is 4000 for all samples"), or talk to someone else ("hey Sam, pass me the pipette"), is not for sand: "for_sand": false and no requests. A value said plainly is dictation; only words that tell sand to write it ("sand, set ...") are the "edit" request.
- "said": the part of Said that is the request, copied letter for letter, without the dictation or talk before or after it ("go to step five. The rotation speed is 4000." gives "go to step five."). Empty when there is no request.
- {called}
{before}
Said: {said}"""  # noqa: E501

CALLED = 'Sand was called by name before these words.'
NOT_CALLED = (
    'Sand was not clearly called by name. Its name is often heard as "Sam", '
    '"San", "son" or "sun": words that ask for a step or a column of this '
    'sheet were said to sand, whatever the name; anything else was not.'
)


BEFORE = (
    '\nSaid to sand just before, and already answered: {before}\n'
    'The words now may go on with that ("in step nine": the same question, for '
    'step 9) or ask it again in other words. Dictation is still not for sand.\n'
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


def prompt(
    said: str, steps: list[dict], shown: int, *, called: bool, before: str = ''
) -> str:
    return PROMPT.format(
        before=BEFORE.format(before=before) if before else '',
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
            go = {'kind': kind, 'action': 'step', 'step': step, **_name(raw)}
            return go if has_step else None
        return {'kind': kind, 'action': raw['action']}
    if kind == 'query' and raw.get('query') in QUERIES:
        request = {'kind': kind, 'query': raw['query']}
        if has_step:
            request['step'] = step
            request.update(_name(raw))
        if raw['query'] in ('empty', 'step'):
            request.update(_samples(raw))
        if raw['query'] in ('column', 'which'):
            if not isinstance(raw.get('column'), str) or not raw['column'].strip():
                return None
            request['column'] = raw['column'].strip()
            if raw['query'] == 'which':
                # null: the samples where it is empty
                request['value'] = _text(raw.get('value')) or None
            else:
                request.update(_samples(raw))
                request.update(_anchor(raw))
        return request
    return _unknown(raw) if kind == 'unknown' else None


def _name(raw: dict) -> dict:
    """The step's type as the model read it off the sheet: the page
    checks the step number against it."""
    name = raw.get('name')
    return {'name': name.strip()} if isinstance(name, str) and name.strip() else {}


MAX_LISTED = 50  # sample numbers or ranges in one request


def _positive(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _text(value: object) -> str:
    """A value as the model gave it, a number too; '' when it is none."""
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return ''
    return str(value).strip()


def _where(raw: object) -> dict | None:
    """A group of samples named by a value of a column."""
    if not isinstance(raw, dict):
        return None
    column, value = _text(raw.get('column')), _text(raw.get('value'))
    if not column or not value:
        return None
    step = raw.get('step')
    where = {'column': column, 'value': value}
    return {**where, 'step': step} if _positive(step) or step == 0 else where


def _anchor(raw: dict) -> dict:
    """The value next to the cell that says which cell is meant ("the
    volume of the acetone"); the page finds it in the sheet."""
    anchor = raw.get('anchor')
    if not isinstance(anchor, dict) or not _text(anchor.get('value')):
        return {}
    found = {'value': _text(anchor['value'])}
    if _text(anchor.get('column')):
        found['column'] = _text(anchor['column'])
    return {'anchor': found}


def _samples(raw: dict) -> dict:
    """Which samples a request is about: {numbers, ranges, first, last,
    all, where}, only the keys that are given and well formed."""
    named = raw.get('samples')
    if isinstance(named, list):
        named = {'numbers': named}
    if not isinstance(named, dict):
        return {}
    chosen: dict = {}
    numbers = named.get('numbers') if isinstance(named.get('numbers'), list) else []
    numbers = list(dict.fromkeys(n for n in numbers if _positive(n)))[:MAX_LISTED]
    if numbers:
        chosen['numbers'] = numbers
    ranges = named.get('ranges') if isinstance(named.get('ranges'), list) else []
    ranges = [
        [min(r), max(r)]
        for r in ranges
        if isinstance(r, list) and len(r) == 2 and all(map(_positive, r))  # noqa: PLR2004
    ][:MAX_LISTED]
    if ranges:
        chosen['ranges'] = ranges
    for end in ('first', 'last'):
        if _positive(named.get(end)):
            chosen[end] = named[end]
    if named.get('all') is True:
        chosen['all'] = True
    where = _where(named.get('where'))
    if where:
        chosen['where'] = where
    return {'samples': chosen} if chosen else {}


def _unknown(raw: dict) -> dict:
    why = raw.get('why')
    return {'kind': 'unknown', 'why': why} if why in WHYS else {'kind': 'unknown'}


def checked(answer: object, said: str = '') -> dict:
    """The model's answer in the shape the page gets; what does not fit
    is dropped, a request of no known shape is 'unknown'. `said`: the
    words it read; the part it calls the request must be in them."""
    if not isinstance(answer, dict):
        return {'for_sand': False, 'complete': True, 'said': '', 'requests': []}
    part = answer.get('said')
    part = part.strip() if isinstance(part, str) else ''
    for_sand = answer.get('for_sand') is True
    raw = answer.get('requests')
    if not for_sand or not isinstance(raw, list):
        raw = []
    return {
        'for_sand': for_sand,
        'complete': answer.get('complete') is not False,
        # not in the words as said: the page takes all of them
        'said': part if raw and part in said else '',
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


class _Refused(ReaderError):
    """The model's server refused the request (a wrong key, a wrong
    model name): asking again changes nothing."""


async def _ask(client: httpx.AsyncClient, url: str, body: dict, headers: dict) -> dict:
    """One call → the JSON object the model wrote."""
    try:
        response = await client.post(url, json=body, headers=headers)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ReaderError(f'the model is not reachable: {exc!r}') from exc
    status = response.status_code
    if status != HTTPStatus.OK:
        busy = status == HTTPStatus.TOO_MANY_REQUESTS or status >= SERVER_ERROR
        raise (ReaderError if busy else _Refused)(f'the model answered {status}')
    try:
        text = response.json()['choices'][0]['message']['content']
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ReaderError('the model gave no answer') from exc
    answer = _json(text) if isinstance(text, str) else None
    if not isinstance(answer, dict):
        raise ReaderError('the model did not answer in JSON')
    return answer


async def read(  # noqa: PLR0913
    reader: Reader,
    said: str,
    steps: list[dict],
    shown: int,
    *,
    called: bool,
    before: str = '',
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    """→ {for_sand, complete, said, requests, seconds}. `before`: the request
    sand answered just before these words, when they came without a
    call. `transport`: tests.

    An answer that is no JSON, or a server that fails, is asked again, up
    to TRIES times within TIMEOUT_S: the user is waiting."""
    body = {
        'model': reader.model,
        'messages': [
            {
                'role': 'user',
                'content': prompt(said, steps, shown, called=called, before=before),
            }
        ],
        'temperature': 0,
        'response_format': {'type': 'json_object'},
    }
    headers = {'Authorization': f'Bearer {reader.api_key}'} if reader.api_key else {}
    url = f'{reader.url.rstrip("/")}/chat/completions'
    start = time.monotonic()
    failure = ReaderError('the model was not asked')
    async with httpx.AsyncClient(transport=transport) as client:
        for _ in range(TRIES):
            left = TIMEOUT_S - (time.monotonic() - start)
            if left <= 0:
                break
            client.timeout = httpx.Timeout(min(TRY_TIMEOUT_S, left))
            try:
                answer = await _ask(client, url, body, headers)
            except _Refused:
                raise
            except ReaderError as exc:
                failure = exc
                continue
            seconds = round(time.monotonic() - start, 2)
            return {**checked(answer, said), 'seconds': seconds}
    raise failure
