"""The assistant's reader: the prompt, the check of the model's answer,
and the call, against a fake model server."""

import json

import httpx
import pytest

from sand.services.assistant_reader import (
    TIMEOUT_S,
    Reader,
    ReaderError,
    checked,
    prompt,
    read,
)

STEPS = [
    {
        'position': 0,
        'title': 'Experiment Info',
        'sub': ['42 samples'],
        'columns': ['Batch'],
    },
    {
        'position': 2,
        'title': '2. Spin Coating',
        'sub': ['PbI2', 'Absorber'],
        'columns': ['Material name', 'Rotation speed [rpm]'],
    },
]
READER = Reader(url='http://model/v1/', model='some-model', api_key='KEY')
GO = {'kind': 'action', 'action': 'step', 'step': 2}


def model(content: str, status: int = 200, seen: list | None = None):
    def answer(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        body = {'choices': [{'message': {'content': content}}]}
        return httpx.Response(status, json=body)

    return httpx.MockTransport(answer)


def test_the_prompt_holds_the_sheet_and_the_step_shown():
    text = prompt('go to step two', STEPS, 2, called=True)
    assert (
        'step 2: 2. Spin Coating (PbI2, Absorber): Material name; Rotation speed [rpm]'
        in text
    )
    assert 'The step on the screen now: step 2' in text
    assert (
        'Experiment Info page ("step": "info" in a request) (42 samples): Batch' in text
    )
    assert 'or "info" for the Experiment Info page' in text
    assert 'Sand was called by name' in text
    assert text.endswith('Said: go to step two')
    unsure = prompt('hi son next', STEPS, 0, called=False)
    assert 'The step on the screen now: the Experiment Info page' in unsure
    assert 'not clearly called' in unsure
    # the values when the outline has them; the proposals' rules for a note only
    assert 'a column may show its value: "= 3000"' in text
    valued = [{**STEPS[1], 'columns': ['Rotation speed [rpm] = 3000']}]
    assert 'Rotation speed [rpm] = 3000' in prompt('x', valued, 2, called=True)
    assert '"proposals": the values said for the sheet' not in text
    assert '"proposals": [...]' not in text
    note = prompt('x', STEPS, 2, called=None)
    assert '"proposals": the values said for the sheet' in note
    assert '"proposals": [...], "unsure": [...]' in note


def test_a_whole_note_is_read_without_a_call_and_may_have_no_step_shown():
    text = prompt('speed 4000 «hi sand, next step»', STEPS, None, called=None)
    assert 'The step on the screen now: not known' in text
    assert 'The words are a whole recording, saved as a note' in text
    assert 'Sand was' not in text
    assert prompt('x', STEPS, 2, called=None).count('step 2') >= 1


def test_the_proposals_and_the_unsure_are_checked_into_their_shape():
    speed = {
        'step': 2,
        'column': ' Rotation speed [rpm] ',
        'value': 4000,
        'unit': 'rpm',
        'old': 3000,
        'from': 'the rotation speed is 4000',
    }
    clear = {'step': 'Info', 'column': 'Batch', 'value': None, 'from': 'no batch'}
    anchored = {
        **speed,
        'column': 'Solvent 1 volume',
        'anchor': {'column': 'Solvent 1 name', 'value': 'DMSO'},
        'samples': {'ranges': [[1, 3]]},
        'from': 'the volume of the DMSO is 100 for samples 1 to 3',
    }
    odd = [
        {'step': 0, 'column': 'x', 'value': '1', 'from': 'x'},  # no step 0
        {'step': 2, 'value': '1', 'from': 'x'},  # no column
        {'step': 2, 'column': 'x', 'value': '1'},  # no words
        {'step': 2, 'column': 'x', 'value': [1], 'from': 'x'},  # no value
        {'step': 2, 'column': 'x', 'value': '1', 'from': 'x', 'samples': 'some'},
        'speed 4000',
    ]
    got = checked(
        {
            'for_sand': False,
            'proposals': [speed, clear, anchored, *odd],
            'unsure': [{'from': 'the time is 10', 'why': 'which step'}, {'why': 'x'}],
        }
    )
    assert got['for_sand'] is False
    assert got['proposals'] == [
        {
            'step': 2,
            'column': 'Rotation speed [rpm]',
            'value': '4000',
            'unit': 'rpm',
            'old': '3000',
            'said_old': None,
            'from': 'the rotation speed is 4000',
        },
        {
            'step': 'info',
            'column': 'Batch',
            'value': '',
            'unit': None,
            'old': None,
            'said_old': None,
            'from': 'no batch',
        },
        {
            'step': 2,
            'column': 'Solvent 1 volume',
            'value': '4000',
            'unit': 'rpm',
            'old': '3000',
            'said_old': None,
            'from': 'the volume of the DMSO is 100 for samples 1 to 3',
            'anchor': {'value': 'DMSO', 'column': 'Solvent 1 name'},
            'samples': {'ranges': [[1, 3]]},
        },
    ]
    # the odd ones with words are shown as unsure, never lost in silence
    assert got['unsure'] == [
        {'from': 'the time is 10', 'why': 'which step'},
        *[{'from': 'x', 'why': 'not understood'}] * 4,
    ]
    # a note's proposals stay when nothing was for sand
    assert checked({'proposals': [speed]})['proposals'] != []
    assert checked({'proposals': 'none'})['proposals'] == []


def test_a_cleared_cell_the_old_value_said_and_a_subbatch_are_kept():
    def one(**raw):
        base = {'step': 2, 'column': 'Layer type', 'from': 'x', 'value': None}
        (got,) = checked({'proposals': [{**base, **raw}]})['proposals']
        return got

    assert one()['value'] == ''
    missing = {'step': 2, 'column': 'Layer type', 'from': 'x'}
    assert checked({'proposals': [missing]})['proposals'] == []
    assert checked({'proposals': [missing]})['unsure'] == [
        {'from': 'x', 'why': 'not understood'}
    ]
    assert one(value='(empty)')['value'] == ''
    assert one(value='Null')['value'] == ''
    assert one(value='4000', old_said=2000)['said_old'] == '2000'
    assert one(samples='all')['samples'] == {'all': True}
    assert one(samples={'numbers': [1], 'subbatch': 'B'})['samples'] == {
        'numbers': [1],
        'subbatch': 'B',
    }
    assert one(samples={'subbatch': 'B'})['samples'] == {'subbatch': 'B'}


def test_the_prompt_says_how_to_clear_and_what_old_said_is():
    text = prompt('x', STEPS, 2, called=None)
    assert 'Clearing a cell' in text and '"value": null' in text
    assert '"old_said"' in text and '"subbatch"' in text


def test_the_experiment_info_is_named_in_a_request_and_step_0_is_kept():
    info = {'kind': 'action', 'action': 'step', 'step': ' Info '}
    zero = {'kind': 'action', 'action': 'step', 'step': 0}
    column = {'kind': 'query', 'query': 'column', 'step': 'info', 'column': 'Batch'}
    got = checked(
        {'for_sand': True, 'complete': True, 'requests': [info, zero, column]}
    )
    assert got['requests'] == [
        {'kind': 'action', 'action': 'step', 'step': 'info'},
        {'kind': 'action', 'action': 'step', 'step': 0},
        {'kind': 'query', 'query': 'column', 'step': 'info', 'column': 'Batch'},
    ]
    odd = {'kind': 'action', 'action': 'step', 'step': 'header'}
    assert checked({'for_sand': True, 'requests': [odd]})['requests'] == [
        {'kind': 'unknown'}
    ]


def test_the_models_answer_is_checked_into_the_list_of_requests():
    column = {
        'kind': 'query',
        'query': 'column',
        'step': 2,
        'column': ' Material name ',
    }
    again = {'kind': 'action', 'action': 'repeat', 'step': 'ignored'}
    got = checked({'for_sand': True, 'complete': True, 'requests': [GO, column, again]})
    assert got == {
        'for_sand': True,
        'complete': True,
        'said': '',
        'requests': [
            GO,
            {**column, 'column': 'Material name'},
            {'kind': 'action', 'action': 'repeat'},
        ],
        'proposals': [],
        'unsure': [],
    }
    # what is not in the list is unknown, never passed on
    odd = [
        {'kind': 'action', 'action': 'delete'},
        {'kind': 'action', 'action': 'step', 'step': 'two'},
        {'kind': 'query', 'query': 'column', 'step': 2},
        {'kind': 'query', 'query': 'empty', 'step': -1, 'value': '4000'},
        'next',
    ]
    assert checked({'for_sand': True, 'requests': odd})['requests'] == [
        {'kind': 'unknown'},
        {'kind': 'unknown'},
        {'kind': 'unknown'},
        {'kind': 'query', 'query': 'empty'},
        {'kind': 'unknown'},
    ]
    # the step's type goes with its number, for the page's check
    named = [{**GO, 'name': ' Spin Coating '}, {**GO, 'name': 7}]
    assert checked({'for_sand': True, 'requests': named})['requests'] == [
        {**GO, 'name': 'Spin Coating'},
        GO,
    ]
    # the samples a request is about: only what is well formed
    some = {'kind': 'query', 'query': 'column', 'column': 'Rotation speed'}

    def samples(named):
        got = checked({'for_sand': True, 'requests': [{**some, 'samples': named}]})
        request = got['requests'][0]
        return 'unknown' if request['kind'] == 'unknown' else request.get('samples')

    assert samples([4, '5', 4, 0, 5]) == {'numbers': [4, 5]}
    # named and not understood: no request, not the column as a whole
    assert samples('all') == {'all': True}  # the one word understood
    assert samples('some') == 'unknown'
    assert samples({'numbers': [0, None]}) == 'unknown'
    assert samples({'numbers': ['A1', ' 7 ']}) == {'numbers': ['A1', 7]}
    assert samples([]) is None
    assert samples({'ranges': [[8, 4], [1], [2, 'x']], 'first': 3, 'last': 0}) == {
        'ranges': [[4, 8]],
        'first': 3,
    }
    assert samples({'all': True, 'numbers': []}) == {'all': True}
    where = {'step': 'info', 'column': ' Variation ', 'value': 20}
    assert samples({'where': where}) == {
        'where': {'column': 'Variation', 'value': '20', 'step': 'info'}
    }
    # 0 is no step: dropped from a group, kept in a request so the page can say so
    assert samples({'where': {**where, 'step': 0}})['where'] == {
        'column': 'Variation',
        'value': '20',
    }
    assert samples({'where': {'column': 'Variation'}}) == 'unknown'
    # the value next to the cell that says which cell is meant
    anchor = {'column': ' Solvent 1 name ', 'value': 'acetone'}
    got = checked({'for_sand': True, 'requests': [{**some, 'anchor': anchor}]})
    assert got['requests'][0]['anchor'] == {
        'value': 'acetone',
        'column': 'Solvent 1 name',
    }
    got = checked({'for_sand': True, 'requests': [{**some, 'anchor': {'column': 'x'}}]})
    assert 'anchor' not in got['requests'][0]
    # which samples have a value; null: have none
    which = {'kind': 'query', 'query': 'which', 'step': 2, 'column': 'Rotation speed'}
    got = checked(
        {
            'for_sand': True,
            'requests': [{**which, 'value': 3000}, which, {**which, 'column': ''}],
        }
    )
    assert got['requests'] == [
        {**which, 'value': '3000'},
        {**which, 'value': None},
        {'kind': 'unknown'},
    ]
    empty = {'kind': 'query', 'query': 'empty', 'step': 2, 'samples': {'last': 2}}
    assert checked({'for_sand': True, 'requests': [empty]})['requests'] == [empty]
    # why it is none of the list, when it is one of the reasons
    whys = [{'kind': 'unknown', 'why': 'edit'}, {'kind': 'unknown', 'why': 'bored'}]
    assert checked({'for_sand': True, 'requests': whys})['requests'] == [
        {'kind': 'unknown', 'why': 'edit'},
        {'kind': 'unknown'},
    ]
    # a step written as 5.0 or "5" is a 5
    loose = [{**GO, 'step': 2.0}, {**GO, 'step': '2'}, {**GO, 'step': True}]
    assert checked({'for_sand': True, 'requests': loose})['requests'] == [
        GO,
        GO,
        {'kind': 'unknown'},
    ]
    # not for sand: no request, whatever the model listed
    assert checked({'for_sand': False, 'requests': [GO]})['requests'] == []
    assert (
        checked({'for_sand': True, 'complete': False, 'requests': []})['complete']
        is False
    )
    assert checked('next step') == {
        'for_sand': False,
        'complete': True,
        'said': '',
        'requests': [],
        'proposals': [],
        'unsure': [],
    }
    # the request's own words, only when they are in what was said
    heard = 'go to step two. The rotation speed is 4000.'
    cut = {'for_sand': True, 'said': ' go to step two. ', 'requests': [GO]}
    assert checked(cut, heard)['said'] == 'go to step two.'
    # in the words' own letters, whatever the model's case and spaces
    assert (
        checked({**cut, 'said': 'Go  to step two'}, heard)['said'] == 'go to step two'
    )
    # a part that is not in the words: which part is the request is not known
    assert checked({**cut, 'said': 'go to step 2'}, heard)['said'] is None
    assert checked({**cut, 'requests': []}, heard)['said'] == ''


def test_the_request_answered_before_goes_with_words_said_without_a_call():
    text = prompt(
        'in step nine', STEPS, 2, called=False, before='what is the thickness'
    )
    assert 'just before, and already answered: what is the thickness' in text
    assert 'Said to sand just before' not in prompt('next', STEPS, 2, called=True)


@pytest.mark.asyncio
async def test_a_whole_note_is_read_without_a_call():
    seen = []
    content = json.dumps({'proposals': [], 'unsure': []})
    got = await read(
        READER,
        'speed 4000',
        STEPS,
        None,
        called=None,
        transport=model(content, seen=seen),
    )
    assert got['proposals'] == [] and got['requests'] == []
    assert 'saved as a note' in json.loads(seen[0].content)['messages'][0]['content']


@pytest.mark.asyncio
async def test_the_model_is_asked_as_an_openai_chat_server():
    seen = []
    content = (
        '```json\n'
        + json.dumps({'for_sand': True, 'complete': True, 'requests': [GO]})
        + '\n```'
    )
    got = await read(
        READER,
        'go to step two',
        STEPS,
        0,
        called=True,
        transport=model(content, seen=seen),
    )
    assert got['requests'] == [GO]
    assert got['seconds'] >= 0
    (request,) = seen
    assert str(request.url) == 'http://model/v1/chat/completions'
    assert request.headers['Authorization'] == 'Bearer KEY'
    body = json.loads(request.content)
    assert body['model'] == 'some-model'
    assert body['temperature'] == 0
    assert 'Said: go to step two' in body['messages'][0]['content']


def answers(*replies, seen: list | None = None):
    """A model server that gives these replies in turn: (status, content)."""
    left = list(replies)

    def answer(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        status, content = left.pop(0)
        if isinstance(content, Exception):
            raise content
        body = {'choices': [{'message': {'content': content}}]}
        return httpx.Response(status, json=body)

    return httpx.MockTransport(answer)


GOOD = json.dumps({'for_sand': True, 'complete': True, 'requests': [GO]})


@pytest.mark.asyncio
async def test_an_answer_that_cannot_be_read_is_asked_again():
    seen = []
    again = answers((200, 'I think so'), (500, ''), (200, GOOD), seen=seen)
    got = await read(READER, 'go to step two', STEPS, 0, called=True, transport=again)
    assert got['requests'] == [GO]
    assert len(seen) == 3  # noqa: PLR2004
    # text in parts, no JSON at all, a server that is down: the same
    parts = [{'type': 'text', 'text': '{}'}]
    down = httpx.ConnectError('down')
    late = answers((200, parts), (200, 'no'), (200, down), (200, GOOD), seen=seen)
    with pytest.raises(ReaderError):
        await read(READER, 'next', STEPS, 0, called=True, transport=late)
    assert len(seen) == 6  # noqa: PLR2004


@pytest.mark.asyncio
async def test_each_try_gets_the_time_left_so_a_slow_model_is_waited_for_once():
    """The first try may wait the whole timeout; a fast failure is asked
    again with what is left. (The request's timeout is checked, no slow
    model is simulated.)"""
    seen = []
    again = answers((500, ''), (200, GOOD), seen=seen)
    await read(READER, 'next', STEPS, 0, called=True, transport=again)
    waits = [r.extensions['timeout']['read'] for r in seen]
    assert TIMEOUT_S - 0.1 < waits[0] <= TIMEOUT_S
    assert 0 < waits[1] <= waits[0]
    seen.clear()
    await read(
        READER,
        'x',
        STEPS,
        None,
        called=None,
        transport=answers((200, GOOD), seen=seen),
        timeout=90,
    )
    assert 89.9 < seen[0].extensions['timeout']['read'] <= 90  # noqa: PLR2004


@pytest.mark.asyncio
async def test_a_refusal_is_not_asked_again():
    seen = []
    with pytest.raises(ReaderError, match='401'):
        await read(
            READER,
            'next',
            STEPS,
            0,
            called=True,
            transport=answers((401, ''), (200, GOOD), seen=seen),
        )
    assert len(seen) == 1


def test_a_reader_without_url_or_model_is_off():
    assert not Reader(url='', model='m', api_key='').available
    assert not Reader(url='http://model', model='', api_key='').available
    assert READER.available
