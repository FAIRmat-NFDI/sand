"""The page matches the same words, on the same examples
(tests/shared/stop_command.json, tests/js/commands.test.mjs)."""

import json
from pathlib import Path

import pytest

from sand.services.stop_command import without_stop

SHARED = Path(__file__).parents[1] / 'shared' / 'stop_command.json'
CASES = json.loads(SHARED.read_text(encoding='utf-8'))['cases']


@pytest.mark.parametrize(('transcript', 'rest'), CASES)
def test_the_stop_command_is_cut_from_the_end(transcript, rest):
    assert without_stop(transcript) == rest
