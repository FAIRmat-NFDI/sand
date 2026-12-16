"""The rules of confirming and rejecting, on plain dicts. The endpoints'
tests (tests/apis) cover them through HTTP."""

from datetime import datetime, timezone

from sand.rules.decisions import (
    not_final,
    not_settled,
    outdated_inputs,
    report_by_key,
    still_matching,
    undecided_keys,
    with_confirmations,
)
from sand.sheet_edit.session import Confirmation

TEXTS = {'n1': 'speed 4000', 'n2': 'anneal 120'}


def report(entry_id, *keys, **fields):
    return {
        'entry_id': entry_id,
        'text': TEXTS[entry_id],
        'ready': [{'key': key} for key in keys],
        **fields,
    }


def status(*reports):
    return {'phase': 'completed', 'inputs': list(reports)}


def confirmed_by(entry_id):
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return Confirmation(by='tester', at=at, input=entry_id)


def test_a_confirmation_made_since_the_run_shows_as_since():
    shown = with_confirmations(status(report('n1', 'a')), {'a': confirmed_by('n1')}, {})
    (n1,) = shown['inputs']
    assert (n1['confirmed'], n1['confirmed_since']) == (['a'], ['a'])
    assert undecided_keys(n1) == []


def test_a_confirmation_is_its_own_inputs_only():
    shown = with_confirmations(
        status(report('n1', 'a'), report('n2', 'a')), {'a': confirmed_by('n1')}, {}
    )
    assert [r['confirmed'] for r in shown['inputs']] == [['a'], []]


def test_a_shared_key_is_the_first_inputs():
    first, second = report('n1', 'a'), report('n2', 'a', 'b')
    assert report_by_key(status(first, second)) == {'a': first, 'b': second}


def test_a_rejection_since_the_run_outdates_the_inputs_below_not_its_own():
    shown = with_confirmations(
        status(report('n1', 'a'), report('n2', 'b')), {}, {'a': {'input': 'n1'}}
    )
    assert outdated_inputs(shown, TEXTS) == {'n2'}


def test_a_changed_text_outdates_its_input_and_the_ones_below():
    read = status(report('n1', 'a'), report('n2', 'b'))
    assert outdated_inputs(read, {**TEXTS, 'n1': 'speed 5000'}) == {'n1', 'n2'}
    assert outdated_inputs(read, {**TEXTS, 'n2': 'anneal 130'}) == {'n2'}


def test_settled_once_every_input_is_read_in_its_words():
    read = status(report('n1', 'a'))
    assert not_settled(read, {'n1': TEXTS['n1']}) is None
    assert 'not read yet' in not_settled(read, TEXTS)
    assert 'deleted' in not_settled(read, {})


def test_final_once_every_edit_is_decided():
    texts = {'n1': TEXTS['n1']}
    waiting = status(report('n1', 'a', 'b', confirmed=['a']))
    assert '1 waiting' in not_final(waiting, texts)
    done = status(report('n1', 'a', 'b', confirmed=['a'], rejected=['b']))
    assert not_final(done, texts) is None


def test_a_decision_goes_once_its_input_no_longer_has_the_edit():
    decisions = {'a': confirmed_by('n1'), 'b': {'input': 'n1'}, 'c': {'input': 'n2'}}
    # n2 was not reported: it keeps its own
    assert still_matching(decisions, {'n1': {'a'}}).keys() == {'a', 'c'}
