"""The server's reader on the examples the page's is tested with
(tests/shared/value_marks.json, tests/js/value-marks-logic.test.mjs)."""

import json
from pathlib import Path

import pytest

from sand.sheet_edit import numbers as reader

SHARED = json.loads(
    (Path(__file__).parents[1] / 'shared' / 'value_marks.json').read_text(
        encoding='utf-8'
    )
)


@pytest.mark.parametrize('case', SHARED['cases'], ids=lambda case: case['text'])
def test_the_server_reads_a_number_at_each_mark(case):
    read = [(n.start, n.end) for n in reader.numbers(case['text'])]
    assert read == [(m['from'], m['to']) for m in case['marks']]


@pytest.mark.parametrize('unit', SHARED['units'] + SHARED['single_letters'])
def test_the_server_reads_each_unit_the_page_knows(unit):
    text = f'5 {unit}'
    (number,) = reader.numbers(text)
    assert number.unit is not None
    assert (number.start, number.end) == (0, len(text))


def test_the_page_has_the_server_s_lists():
    assert set(SHARED['lab_speech']) == set(reader._LAB_SPEECH)
    assert set(SHARED['not_units']) == reader._NOT_UNITS
    assert set(SHARED['single_letters']) == reader._SINGLE_LETTERS
