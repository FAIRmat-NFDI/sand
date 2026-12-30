"""What was said to the lab view's assistant, read by a language model.

The model only names the request (show a step, read a column, ...) from
a fixed list; the page checks it against the sheet and answers from the
sheet itself, so no value ever comes from the model. The model is any
server that speaks the OpenAI chat API (the lab's hosted one, or a
commercial one while developing): nothing provider-specific here.
"""

import json
import os
import re
import time
from dataclasses import dataclass
from http import HTTPStatus

import httpx

PROMPT_VERSION = 'v17'
TIMEOUT_S = 6.0  # the user waits for the answer; the chat shows the wait
TRIES = 3  # a fast failure (a server error, no JSON) is asked again
NOTE_TIMEOUT_S = 90.0  # a saved note, read by the edit job: nobody waits
SERVER_ERROR = 500

ACTIONS = ('step', 'next', 'previous', 'repeat')
QUERIES = ('column', 'empty', 'step', 'samples', 'where', 'which')
# why a request is none of the list: sand's line says which
WHYS = ('edit', 'outside', 'unclear')
INFO_STEP = 'info'  # the Experiment Info page in a request; it is no step

# TODO: the misheard examples are one session's, with one transcriber. Not
# sure this is flexible; a better transcript may make them needless.
PROMPT = """You read what a lab worker said to "sand", a voice assistant that shows one step of an experiment sheet at a time. The words come from a speech transcriber and can be wrong ("step six of meeting" for "annealing", "spin coding" for "spin coating", "solvent wine" for "solvent one", "hi son" for "hi sand").

The sheet's Experiment Info page and its steps, with their columns (a column may show its value: "= 3000"; "= 100 (samples 1–5) / 120 (samples 7–13)" when samples differ; "(empty)"; "(formula)" is computed and cannot be written):
{sheet}

The step on the screen now: {shown}

Return JSON: {{"for_sand": true|false, "complete": true|false, "said": "...", "requests": [...]{shape}}}. Each request is one of:
  {{"kind": "action", "action": "step", "step": N, "name": "<type of step N>"}}   show step N ("the first step" is step 1)
  {{"kind": "action", "action": "next"}}                   the step after the one on the screen
  {{"kind": "action", "action": "previous"}}
  {{"kind": "action", "action": "repeat"}}                 say the last answer again ("repeat", "say that again", "what did you say", "once more", "sorry, I did not hear you")
  {{"kind": "query", "query": "column", "step": N, "name": "<type of step N>", "column": "<a column of that step, exactly as listed>"}}
  {{"kind": "query", "query": "empty", "step": N}}         which columns of step N are empty, missing, not filled
  {{"kind": "query", "query": "step", "step": N}}          what step N is or holds: its fields, its values ("what fields are there in step N", "what is in step N")
  {{"kind": "query", "query": "which", "step": N, "name": "<type of step N>", "column": "<a column of that step>", "value": "<value>"}}   which, or how many, samples have that value in the column ("which samples were annealed at 120", "how many samples have PbI2"); "value": null for the samples where the column is empty ("which samples have no thickness")
  {{"kind": "query", "query": "samples"}}                  how many samples there are in all
  {{"kind": "query", "query": "where"}}                    which step is on the screen
  {{"kind": "unknown", "why": "edit"}}                     asks sand to write or change a value in the sheet ("set the rotation speed to 4000", "change the material to silver"); the value itself is also a proposal below
  {{"kind": "unknown", "why": "outside"}}                  asks for something else sand cannot do or the sheet does not hold ("what is the weather", "start a timer", "compare it with the last batch")
  {{"kind": "unknown", "why": "unclear"}}                  said to sand, but the words make no request

Rules:
- "step": the number of a step, or "info" for the Experiment Info page, the sheet's header. It is no step: "step zero" is "step": 0, and sand answers that there is no step 0.
- "name": with every numbered "step": N, the type of that step as the sheet lists it ("Spin Coating"), so the number can be checked against it; none with "info".
- "samples": in a "column", "empty" or "step" request that is about certain samples, which ones. One or more of: {{"numbers": [4, 5]}} ("sample 4 and sample 5's temperature"; a sample named otherwise as it is said: ["A1"]), {{"ranges": [[4, 8]]}} ("samples 4 to 8"), {{"first": 3}}, {{"last": 2}}, {{"all": true}} ("for each sample", "sample by sample", "which sample has which"), {{"where": {{"step": N, "column": "<a column of step N>", "value": "<value>"}}}} for a group named by a value ("the 20 minute ones", "the samples with PbI2"; a group of the Experiment Info is "step": "info"). Leave "samples" out when no samples are named: the answer is then for the column as a whole.
- "anchor": in a "column" request, when the user says which cell they mean by a value next to it and not by the column's number ("the volume of the acetone", "the thickness of the C60", "how long was the isopropanol cleaning"): {{"column": "<a column of that step that would hold that value, e.g. Solvent 1 name>", "value": "<the value as said>"}}. "column" is then any one of the numbered columns asked for ("Solvent 1 volume"): sand finds the number from the sheet. Leave it out when the column is named plainly.
- A step may be named by its number or by its type. When both are said and disagree, trust the number.
- A question that names no step is about the step on the screen.
- Usually one request. Two only when two things were asked ("go to step 5 and tell me what is empty").
- "complete": false when the words stop in the middle of a request ("what is the", "can you go to"): more will follow. Then "requests" is what they ask so far, or empty.
- Dictation of values ("the rotation speed is 4000 for all samples"), or talk to someone else ("hey Sam, pass me the pipette"), is not for sand: "for_sand": false and no requests. A value said plainly is dictation; only words that tell sand to write it ("sand, set ...") are the "edit" request.
- "said": the part of Said that is the request, copied letter for letter, without the dictation or talk before or after it ("go to step five. The rotation speed is 4000." gives "go to step five."). Empty when there is no request.
- {called}
{proposals}{before}
Said: {said}"""  # noqa: E501

CALLED = 'Sand was called by name before these words.'
NOT_CALLED = (
    'Sand was not clearly called by name. Its name is often heard as "Sam", '
    '"San", "son" or "sun": words that ask for a step or a column of this '
    'sheet, or to hear the last answer again, were said to sand, whatever '
    'the name; anything else was not.'
)


NOTE = (
    'The words are a whole recording, saved as a note. What was said to sand '
    'is marked «...» and was answered then: "requests" is empty. The values '
    'dictated between are the proposals.'
)

# the proposals, asked for a note only: the lab view's reader answers
# within seconds, and its page shows no proposals yet
SHAPE = ', "proposals": [...], "unsure": [...]'
PROPOSALS = """
"proposals": the values said for the sheet, each one:
  {"step": N, "column": "<a column of step N, exactly as listed>", "value": "<the value>", "unit": "<the unit said with a number, or null>", "samples": {...}, "anchor": {...}, "old": "<the value the column shows above, or null>", "old_said": "<the current value as they said it, or null>", "from": "<the words it comes from>"}
"unsure": a value said for the sheet that fits more than one cell, or no cell: {"from": "<the words>", "why": "<what is not clear: which step, which column>"}
Rules for proposals:
- A value said plainly ("the rotation speed is 4000", "we spin coated for ten seconds") is a proposal, and so is a value sand is told to write ("sand, set the rotation speed to 4000"). Talk about what is being done ("we are doing the spin coating now"), a question ("what is the rotation speed?") and words marked «...» (said to sand, answered then) are no proposal.
- "value": a number in digits, without its unit ("2,500 rpm" is "2500" with "unit": "rpm"; "four thousand" is "4000"); text as said, spelled as said ("30min" stays "30min"), but the sheet's spelling where it is clearly the same word ("ethanol" is "Ethanol" when the sheet writes it so). Hesitation and restarts are not part of a value ("ethyl propanol, an x... an acetone mixture" is "ethyl propanol and acetone mixture").
- A value said again for the same cell corrects the one before ("200 2,000 rpm" is 2000; "2500, no, 2000" is 2000): one proposal, the last value.
- Clearing a cell ("clear the layer type", "remove the thickness", "no solvent 2") is "value": null. "(empty)" is never a value.
- "old_said": the value they say the cell holds now ("from 2000 to 4000", "the 3000 should be 4000": "2000", "3000"), copied as said; null when they say none. "old" is the sheet's value, "old_said" theirs.
- No step named: the step on the screen, when one is given above. None given: the one step that has the column; the column in several steps is "unsure", not a guess.
- "samples": as in a request, with "subbatch": "<as said>" when they name one ("batch B", "second subbatch"); left out when none are named: all samples. "anchor": as in a request ("the volume of the DMSO": "column": "Solvent 1 volume", "anchor": {"column": "Solvent 1 name", "value": "DMSO"}; sand finds the number). The anchor may be a value these same words set just before.
- "old": the value the sheet shows above for that column, copied; null when it shows none or the samples differ.
- "from": the words the proposal comes from, copied letter for letter: one stretch of Said as it stands, the value with the name it was said with, never completed with words from elsewhere ("speed 3500 and annealing time 12 for samples 1 to 5": the first is from "speed 3500"; the samples are a field, not words to add).
"""

BEFORE = (
    '\nSaid to sand just before, and already answered: {before}\n'
    'The words now may go on with that ("in step nine": the same question, for '
    'step 9), ask it again in other words, say a word of it anew ("Ethanol." '
    'after a misheard "isanol": the same question, for ethanol), or ask to hear '
    'the answer again. Dictation is still not for sand.\n'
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


def configured(settings) -> Reader:
    """The reader of sand's settings (apis/__init__.py): the key falls
    back to the SAND_ASSISTANT_LLM_KEY environment variable."""
    return Reader(
        url=settings.assistant_llm_url,
        model=settings.assistant_llm_model,
        api_key=settings.assistant_llm_api_key
        or os.environ.get('SAND_ASSISTANT_LLM_KEY', ''),
    )


def sheet_text(steps: list[dict]) -> str:
    lines = []
    for step in steps:
        sub = f' ({", ".join(step["sub"])})' if step.get('sub') else ''
        columns = '; '.join(step.get('columns', []))
        if step['position'] == 0:
            head = 'Experiment Info page ("step": "info" in a request)'
        else:
            head = f'step {step["position"]}: {step["title"]}'
        lines.append(f'{head}{sub}: {columns}')
    return '\n'.join(lines)


def prompt(
    said: str,
    steps: list[dict],
    shown: int | None,
    *,
    called: bool | None,
    before: str = '',
) -> str:
    """`called` None: a saved note, read whole (the edit job); `shown`
    None: the step it was made on is not known."""
    if shown is None:
        on_screen = 'not known'
    else:
        on_screen = 'the Experiment Info page' if shown == 0 else f'step {shown}'
    if called is None:
        mode = NOTE
    else:
        mode = CALLED if called else NOT_CALLED
    return PROMPT.format(
        before=BEFORE.format(before=before) if before else '',
        sheet=sheet_text(steps),
        shown=on_screen,
        called=mode,
        shape=SHAPE if called is None else '',
        proposals=PROPOSALS if called is None else '',
        said=said,
    )


def _request(raw: object) -> dict | None:
    """One request in the list's shape, or None: the model's JSON is
    never trusted to be it."""
    if not isinstance(raw, dict):
        return None
    step = _step(raw)
    # 0 is kept: the page answers that there is no step 0
    has_step = step == INFO_STEP or (
        isinstance(step, int) and not isinstance(step, bool) and step >= 0
    )
    kind = raw.get('kind')
    if kind == 'action' and raw.get('action') in ACTIONS:
        if raw['action'] == 'step':
            go = {'kind': kind, 'action': 'step', 'step': step, **_name(raw)}
            return go if has_step else None
        return {'kind': kind, 'action': raw['action']}
    if kind == 'query' and raw.get('query') in QUERIES:
        return _query(raw, {'step': step, **_name(raw)} if has_step else {})
    return _unknown(raw) if kind == 'unknown' else None


def _step(raw: dict) -> object:
    """The step as the model wrote it: a number (5.0 and "5" too), or
    'info' for the Experiment Info page, however it is spelt."""
    step = raw.get('step')
    if isinstance(step, float) and step.is_integer():
        return int(step)
    if isinstance(step, str):
        if step.isdecimal():
            return int(step)
        if step.strip().lower() == INFO_STEP:
            return INFO_STEP
    return step


def _query(raw: dict, step: dict) -> dict | None:
    query = raw['query']
    request = {'kind': 'query', 'query': query, **step}
    if query in ('column', 'which'):
        if not _text(raw.get('column')):
            return None
        request['column'] = _text(raw['column'])
    if query == 'which':
        # null: the samples where it is empty
        request['value'] = _text(raw.get('value')) or None
    if query == 'column':
        request.update(_anchor(raw))
    if query in ('column', 'empty', 'step'):
        samples = _samples(raw)
        # samples named, and nothing of it understood: not the answer
        # for all of them
        if samples is None:
            return None
        request.update(samples)
    return request


def _name(raw: dict) -> dict:
    """The step's type as the model read it off the sheet: the page
    checks the step number against it."""
    name = raw.get('name')
    return {'name': name.strip()} if isinstance(name, str) and name.strip() else {}


MAX_LISTED = 50  # sample numbers or ranges in one request
MAX_LABEL = 20
MAX_PROPOSALS = 100
CLEARED = {
    '(empty)',
    'null',
}  # a value the model writes for a cleared cell  # proposals or unsure items read from one note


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
    step = _step(raw)
    where = {'column': column, 'value': value}
    return {**where, 'step': step} if _positive(step) or step == INFO_STEP else where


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


def _label(value: object) -> int | str | None:
    """A sample as it is named: its number, or a label like "A1"."""
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value.strip())
    if _positive(value):
        return value
    return value.strip()[:MAX_LABEL] or None if isinstance(value, str) else None


def _samples(raw: dict) -> dict | None:
    """Which samples a request is about: {numbers, ranges, first, last,
    all, where}, only the keys that are given and well formed. {} when
    none are named, None when what is named is not understood."""
    named = raw.get('samples')
    if not named:
        return {}
    if isinstance(named, str) and named.strip().casefold() == 'all':
        named = {'all': True}
    if isinstance(named, list):
        named = {'numbers': named}
    if not isinstance(named, dict):
        return None
    chosen: dict = {}
    numbers = named.get('numbers') if isinstance(named.get('numbers'), list) else []
    numbers = list(dict.fromkeys(filter(None, map(_label, numbers))))[:MAX_LISTED]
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
    if _text(named.get('subbatch')):
        chosen['subbatch'] = _text(named['subbatch'])
    where = _where(named.get('where'))
    if where:
        chosen['where'] = where
    # named, and nothing of it understood: not the column as a whole
    return {'samples': chosen} if chosen else None


def _unknown(raw: dict) -> dict:
    why = raw.get('why')
    return {'kind': 'unknown', 'why': why} if why in WHYS else {'kind': 'unknown'}


def _placed(part: str, said: str) -> str | None:
    """The part of `said` the model copied as the request, in `said`'s
    own letters: models change case and spaces. None: not in it."""
    words = part.split()
    if not words:
        return None
    found = re.search(r'\s+'.join(map(re.escape, words)), said, re.IGNORECASE)
    return found.group(0) if found else None


def checked(answer: object, said: str = '') -> dict:
    """The model's answer in the shape the page gets; what does not fit
    is dropped, a request of no known shape is 'unknown'. `said`: the
    words it read. The answer's "said" is the part of them that is the
    request: '' when the model names none (all of them are), None when
    it names one that is not in the words (which part is, is then not
    known)."""
    if not isinstance(answer, dict):
        return {
            'for_sand': False,
            'complete': True,
            'said': '',
            'requests': [],
            'proposals': [],
            'unsure': [],
        }
    part = answer.get('said')
    part = part.strip() if isinstance(part, str) else ''
    for_sand = answer.get('for_sand') is True
    raw = answer.get('requests')
    if not for_sand or not isinstance(raw, list):
        raw = []
    return {
        'for_sand': for_sand,
        'complete': answer.get('complete') is not False,
        'said': _placed(part, said) if raw and part else '',
        'requests': [_request(r) or {'kind': 'unknown'} for r in raw],
        'proposals': _listed(answer.get('proposals'), _proposal),
        'unsure': _listed(answer.get('unsure'), _unsure) + _dropped(answer),
    }


def _listed(raw: object, one) -> list[dict]:
    items = raw if isinstance(raw, list) else []
    return [p for p in map(one, items[:MAX_PROPOSALS]) if p is not None]


def _dropped(answer: dict) -> list[dict]:
    """Proposals in no shape code can check, but with words: shown as
    unsure, so a value the model heard is never lost in silence."""
    items = answer.get('proposals')
    items = items if isinstance(items, list) else []
    return [
        {'from': _text(raw['from']), 'why': 'not understood'}
        for raw in items[:MAX_PROPOSALS]
        if isinstance(raw, dict) and _text(raw.get('from')) and _proposal(raw) is None
    ]


def _proposal(raw: object) -> dict | None:
    """One proposal in its shape, or None: without a step, a column, a
    value and its words there is nothing code can check. A number is
    kept as its text; an explicit "value": null clears the cell, a
    missing one is no proposal."""
    if not isinstance(raw, dict):
        return None
    step = _step(raw)
    if not _positive(step) and step != INFO_STEP:
        return None
    column, said = _text(raw.get('column')), _text(raw.get('from'))
    if 'value' not in raw:  # only an explicit null clears the cell
        return None
    value = raw.get('value')
    if isinstance(value, bool):
        value = 'TRUE' if value else 'FALSE'
    if isinstance(value, str) and value.strip().casefold() in CLEARED:
        value = None
    if (
        not column
        or not said
        or not (value is None or isinstance(value, str | int | float))
    ):
        return None
    samples = _samples(raw)
    if samples is None:
        return None
    return {
        'step': step,
        'column': column,
        'value': _text(value) if value is not None else '',
        'unit': _text(raw.get('unit')) or None,
        'old': _text(raw.get('old')) or None,
        'said_old': _text(raw.get('old_said')) or None,
        'from': said,
        **_anchor(raw),
        **samples,
    }


def _unsure(raw: object) -> dict | None:
    if not isinstance(raw, dict) or not _text(raw.get('from')):
        return None
    return {'from': _text(raw['from']), 'why': _text(raw.get('why'))}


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


class ModelRefused(ReaderError):
    """The model's server refused the request (a wrong key, a wrong
    model name): asking again changes nothing."""


def request(  # noqa: PLR0913
    reader: Reader,
    said: str,
    steps: list[dict],
    shown: int | None,
    *,
    called: bool | None,
    before: str = '',
) -> tuple[str, dict, dict]:
    """The call as the OpenAI chat API takes it: (url, body, headers).
    The evaluation asks with it too, so it asks exactly as sand does."""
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
    return f'{reader.url.rstrip("/")}/chat/completions', body, headers


async def ask(client: httpx.AsyncClient, url: str, body: dict, headers: dict) -> dict:
    """One call → the JSON object the model wrote."""
    try:
        response = await client.post(url, json=body, headers=headers)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ReaderError(f'the model is not reachable: {exc!r}') from exc
    status = response.status_code
    if status != HTTPStatus.OK:
        busy = status == HTTPStatus.TOO_MANY_REQUESTS or status >= SERVER_ERROR
        raise (ReaderError if busy else ModelRefused)(f'the model answered {status}')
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
    shown: int | None,
    *,
    called: bool | None,
    before: str = '',
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = TIMEOUT_S,
) -> dict:
    """→ {for_sand, complete, said, requests, proposals, unsure, seconds}.
    `before`: the request sand answered just before these words, when
    they came without a call. `transport`: tests. `timeout`: for all
    tries together; the edit job gives a note NOTE_TIMEOUT_S.

    Each try gets the time left of the timeout: a slow model is given
    the whole wait once, not a short wait three times. An answer that is
    no JSON, or a server that fails fast, is asked again, up to TRIES
    times within the timeout."""
    url, body, headers = request(
        reader, said, steps, shown, called=called, before=before
    )
    start = time.monotonic()
    failure = ReaderError('the model was not asked')
    async with httpx.AsyncClient(transport=transport) as client:
        for _ in range(TRIES):
            left = timeout - (time.monotonic() - start)
            if left <= 0:
                break
            client.timeout = httpx.Timeout(left)
            try:
                answer = await ask(client, url, body, headers)
            except ModelRefused:
                raise
            except ReaderError as exc:
                failure = exc
                continue
            seconds = round(time.monotonic() - start, 2)
            return {**checked(answer, said), 'seconds': seconds}
    raise failure
