"""What was said to sand is marked «…» in the transcript. The page
matches the same stop words, on the same examples (tests/shared/marks.json,
tests/js/commands.test.mjs)."""

import json
from pathlib import Path

import pytest

from sand.services.marks import Utterance, mark, mark_requests, mark_stop, unmarked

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
    taken = [
        Utterance('Hi, Sand. Go to step 5.'),
        Utterance('annealing temperature in step 6?'),
    ]
    assert mark(LIVE, taken) == (
        'spin coating at 3000 rpm for all samples. «Hi, Sand. Go to step 5.» '
        'then annealing at 100 degrees. «annealing temperature in step 6?» '
        'Hey Sam, pass me the pipette. «Hey Sand, stop recording.»'
    )


def test_the_mark_starts_at_the_wake_word_not_at_the_utterance():
    text = 'okay and then, hi sand what is empty in step 4'
    assert (
        mark_requests(text, [Utterance(text)])
        == 'okay and then, «hi sand what is empty in step 4»'
    )


def test_a_wake_word_before_a_pause_is_marked_with_the_request_after_it():
    text = 'spun coat. Hi, Sand. Go to step 5. then annealing.'
    taken = [Utterance('Go to step 5.', pending=True)]
    assert (
        mark_requests(text, taken)
        == 'spun coat. «Hi, Sand. Go to step 5.» then annealing.'
    )
    # two requests in the piece after the pause: the whole piece
    text = 'dry. Hi Sand. go to step 5. Hi Sand, what is the rotation speed?'
    taken = [Utterance('go to step 5. Hi Sand, what is the rotation speed?', True)]
    assert (
        mark_requests(text, taken)
        == 'dry. «Hi Sand. go to step 5. Hi Sand, what is the rotation speed?»'
    )
    # no wake word before it (lost): the piece alone
    taken = [Utterance('go to step 5.', True)]
    assert mark_requests('dry. go to step 5.', taken) == 'dry. «go to step 5.»'


def test_a_repeated_piece_marks_the_one_taken():
    text = 'next step. hi sand go to step 2. next step.'
    taken = [Utterance('hi sand go to step 2.'), Utterance('next step.')]
    assert (
        mark_requests(text, taken) == 'next step. «hi sand go to step 2.» «next step.»'
    )
    # a follow-up that repeats the words of the marked request
    text = 'hi sand go to step 5. go to step 5.'
    taken = [Utterance('hi sand go to step 5.'), Utterance('go to step 5.')]
    assert mark_requests(text, taken) == '«hi sand go to step 5.» «go to step 5.»'


def test_an_utterance_not_in_the_transcript_or_marked_already_is_left():
    text = 'the film is dry. «hi sand next step»'
    taken = [Utterance('hi sand next step'), Utterance('hi sand previous step')]
    assert mark_requests(text, taken) == text
    assert mark_requests(text, [Utterance('')]) == text
    # never a mark inside a mark
    text = 'a «hi sand go to step 5 please» b'
    assert mark_requests(text, [Utterance('go to step 5')]) == text


def test_the_note_without_what_was_said_to_sand():
    marked = mark(LIVE, [Utterance('Hi, Sand. Go to step 5.')])
    assert unmarked(marked) == (
        'spin coating at 3000 rpm for all samples. then annealing at 100 degrees. '
        'annealing temperature in step 6? Hey Sam, pass me the pipette.'
    )


def test_a_call_that_is_no_wake_word_is_marked_from_the_requests_words():
    # "Hi, son": sand's name misheard; what was said before it is the note's
    piece = 'The speed is 4000. Hi, son. Go to step five.'
    taken = [Utterance(piece, words='Hi, son. Go to step five.')]
    assert (
        mark_requests(piece, taken) == 'The speed is 4000. «Hi, son. Go to step five.»'
    )
    # the words go on in the next piece: this piece's end is their start
    first = 'Okay. Hi, son. What is the'
    taken = [Utterance(first, words='Hi, son. What is the material name?')]
    assert mark_requests(first, taken) == 'Okay. «Hi, son. What is the»'
    # a piece with none of the request's words is the note's
    taken = [Utterance('go to step 5.', words='something else')]
    assert mark_requests('dry. go to step 5.', taken) == 'dry. go to step 5.'


def test_only_the_requests_words_are_marked_when_dictation_is_around_them():
    # one piece, no pause: the reader cut the request out of it
    piece = 'Hi sand, go to step five. The rotation speed is 4000.'
    taken = [Utterance(piece, words='go to step five.')]
    assert (
        mark_requests(piece, taken)
        == '«Hi sand, go to step five.» The rotation speed is 4000.'
    )
    # over two pieces: the first from its wake word, the second to the words' end
    text = 'Okay. Hi sand, what is the material name in step nine? It is silver.'
    words = 'what is the material name in step nine?'
    taken = [
        Utterance('Okay. Hi sand, what is the material name', words=words),
        Utterance('in step nine? It is silver.', words=words),
    ]
    assert mark_requests(text, taken) == (
        'Okay. «Hi sand, what is the material name» «in step nine?» It is silver.'
    )
    # after a wake word and a pause
    text = 'dry. Hi Sand. go to step 5. then annealing.'
    taken = [Utterance('go to step 5. then annealing.', True, 'go to step 5.')]
    assert mark_requests(text, taken) == 'dry. «Hi Sand. go to step 5.» then annealing.'


def test_dictation_heard_while_a_request_was_read_is_not_marked():
    # three pieces joined before the first reading; the reader cut the request
    text = 'Hi Sand, what is the material name? The rotation speed is 4000.'
    words = 'what is the material name?'
    taken = [
        Utterance('Hi Sand, what is the', words=words),
        Utterance('material name?', words=words),
        Utterance('The rotation speed is 4000.', words=words),
    ]
    assert mark_requests(text, taken) == (
        '«Hi Sand, what is the» «material name?» The rotation speed is 4000.'
    )
    # a piece in the middle of the words is marked whole
    words = 'what is the material name in step nine?'
    taken = [Utterance('material name', words=words)]
    assert mark_requests('a material name b', taken) == 'a «material name» b'
