"""What was said to sand is marked «…» in the transcript. The page
matches the same stop words, on the same examples (tests/shared/marks.json,
tests/js/commands.test.mjs)."""

import json
from pathlib import Path

import pytest

from sand.services.marks import mark, mark_requests, mark_stop, unmarked

SHARED = Path(__file__).parents[1] / 'shared' / 'marks.json'
CASES = json.loads(SHARED.read_text(encoding='utf-8'))['cases']


@pytest.mark.parametrize(('transcript', 'marked'), CASES)
def test_the_stop_command_at_the_end_is_marked(transcript, marked):
    assert mark_stop(transcript) == marked


def test_marking_twice_marks_once():
    once = mark_stop('dry now. Hey Sand, stop recording.')
    assert mark_stop(once) == once


LIVE = (
    'spin coating at 3000 rpm for all samples. Hi, Sand. Go to step 5. '
    'then annealing at 100 degrees. annealing temperature in step 6? '
    'Hey Sam, pass me the pipette. Hey Sand, stop recording.'
)


def test_the_utterances_the_assistant_took_requests_from_are_marked():
    taken = ['Hi, Sand. Go to step 5.', 'annealing temperature in step 6?']
    assert mark(LIVE, taken) == (
        'spin coating at 3000 rpm for all samples. «Hi, Sand. Go to step 5.» '
        'then annealing at 100 degrees. «annealing temperature in step 6?» '
        'Hey Sam, pass me the pipette. «Hey Sand, stop recording.»'
    )


def test_the_mark_starts_at_the_wake_word_not_at_the_utterance():
    text = 'okay and then, hi sand what is empty in step 4'
    assert (
        mark_requests(text, [text])
        == 'okay and then, «hi sand what is empty in step 4»'
    )


def test_an_utterance_not_in_the_transcript_or_marked_already_is_left():
    text = 'the film is dry. «hi sand next step»'
    assert mark_requests(text, ['hi sand next step', 'hi sand previous step']) == text
    assert mark_requests(text, ['']) == text


def test_the_note_without_what_was_said_to_sand():
    marked = mark(LIVE, ['Hi, Sand. Go to step 5.'])
    assert unmarked(marked) == (
        'spin coating at 3000 rpm for all samples. then annealing at 100 degrees. '
        'annealing temperature in step 6? Hey Sam, pass me the pipette.'
    )
