"""The rules the page has too, on the examples both are tested with
(tests/shared/decision_rules.json, tests/js/shared-rules.test.mjs)."""

import json
from pathlib import Path

import pytest

from sand.rules.decisions import (
    not_final,
    not_settled,
    outdated_inputs,
    undecided_keys,
)
from sand.rules.job_status import ShownReport

SHARED = Path(__file__).parents[1] / 'shared' / 'decision_rules.json'
CASES = json.loads(SHARED.read_text(encoding='utf-8'))['cases']


@pytest.mark.parametrize('case', CASES, ids=lambda case: case['name'])
def test_the_server_decides_as_the_examples_say(case):
    status = {'phase': 'completed', 'inputs': case['reports']}
    texts = {note['entry_id']: note['text'] for note in case['notes']}
    undecided = [key for report in case['reports'] for key in undecided_keys(report)]
    assert undecided == case['undecided']
    assert sorted(outdated_inputs(status, texts)) == case['outdated']
    assert (not_settled(status, texts) is None) == case['settled']
    assert (not_final(status, texts) is None) == case['download']


def test_the_examples_use_only_fields_a_report_has():
    used = {field for case in CASES for report in case['reports'] for field in report}
    assert used <= ShownReport.__annotations__.keys()
