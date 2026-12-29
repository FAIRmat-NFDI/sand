"""The evaluation's cases and judgement, without a model: every case
resolves on the synthetic sheet, and the judge counts right."""

import json
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / 'evals' / 'sheet_edit'))

import run_testcases as rt  # noqa: E402
from synthetic_sheet import build_lab  # noqa: E402

from sand.sheet_edit.apply import interpret_instruction  # noqa: E402
from sand.sheet_edit.catalog import build  # noqa: E402
from sand.sheet_edit.edits import (  # noqa: E402
    Anchor,
    Edit,
    NotFound,
    ProposedEdits,
    Samples,
)

CASES = rt.HERE / 'testcases.json'
MIN_CASES = 20


@pytest.fixture(scope='module')
def catalog(synthetic_xlsx):
    return build(synthetic_xlsx)


@pytest.fixture(scope='module')
def cases(catalog):
    return rt.load_cases(CASES, catalog)


def test_every_case_resolves_on_the_synthetic_sheet(cases):
    assert len(cases) >= MIN_CASES
    for case in cases:
        assert case.text
        nothing = ('noop', 'marked-request-is-no-edit')
        assert case.edits or case.flagged or case.unresolved or case.id in nothing
        for want in case.edits:
            assert want.rows, case.id


def test_an_unknown_column_or_sample_is_refused_when_loading(catalog):
    with pytest.raises(ValueError, match='0 columns match'):
        rt.column_id(2, 'Humidity', catalog)
    with pytest.raises(ValueError, match='no sample'):
        rt.rows_of(['6'], catalog)
    # a label string is not read letter by letter ("12" is not 1 and 2)
    with pytest.raises(ValueError, match='a list of sample labels'):
        rt.rows_of('12', catalog)


def _proposal(  # noqa: PLR0913, PLR0917
    case, catalog, new=None, rows=None, said=None, unit=None, want=None
):
    """What a perfect model would answer for a case with one expected edit;
    `new`, `rows`, `said` and `unit` make it a wrong one. `want`: the
    edit, for a case that expects none."""
    want = want or case.edits[0]
    column = next(c for c in catalog.columns if c.id == want.target)
    held = column.groups[0].value
    old = None if held is None else str(held)
    labels = [s.label for s in catalog.samples if s.row in (rows or want.rows)]
    spec = (
        'all'
        if len(labels) == len(catalog.samples)
        else Samples(samples=labels, subbatch=None)
    )
    edit = Edit(
        target=want.target,
        rows=spec,
        anchor=None,
        old=old,
        new=want.new if new is None else new,
        unit=unit,
        said=case.text if said is None else said,
    )
    return ProposedEdits(edits=[edit], unresolved=[])


def test_the_judge_counts_a_right_answer(cases, catalog, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'range')
    answer = _proposal(case, catalog)
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer)
    )
    assert verdict.ok
    assert (verdict.proposed, verdict.missed, verdict.invented) == (1, 0, 0)


def test_the_judge_counts_wrong_rows_and_values(cases, catalog, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'range')
    # the value check passes a number the words hold: a wrong value
    # that would be written
    wrong_value = _proposal(case, catalog, new='4400', said='rotation speed 4400')
    verdict = rt.judge(
        case,
        interpret_instruction(
            case.text + ' and rotation speed 4400',
            synthetic_xlsx,
            lambda t, c: wrong_value,
        ),
    )
    assert not verdict.ok
    assert (verdict.missed, verdict.collateral) == (1, 1)
    # the value is right but on every sample: the samples check marks it
    # (the user named 1 to 3); wrong, but shown with a warning
    wrong_rows = _proposal(case, catalog, rows=tuple(s.row for s in catalog.samples))
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: wrong_rows)
    )
    assert not verdict.ok
    assert (verdict.missed, verdict.collateral, verdict.wrong_checked) == (1, 1, 1)
    assert rt.summarize([verdict])['wrong_unchecked'] == 0


def test_the_judge_wants_a_refusal_where_the_case_asks_one(cases, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'unknown-column')
    said = NotFound(reason='not_found', said=case.text)
    nothing = ProposedEdits(edits=[], unresolved=[said])
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: nothing)
    )
    assert verdict.ok
    silent = ProposedEdits(edits=[], unresolved=[])
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: silent)
    )
    assert not verdict.ok
    assert verdict.notes == ['expected not_found or unsure, got no unresolved item']


def test_a_flagged_column_that_gets_written_fails_the_case(
    cases, catalog, synthetic_xlsx
):
    case = next(c for c in cases if c.id == 'wrong-kind')
    (target,) = case.flagged
    edit = Edit(
        target=target, rows='all', anchor=None, old='3000', new='fast', said=case.text
    )
    answer = ProposedEdits(edits=[edit], unresolved=[])
    # ground refuses the word in a numeric column: flagged, as asked
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer)
    )
    assert verdict.ok and verdict.written == 0
    # a number the user did not say would be written: the worst outcome
    edit = Edit(
        target=target, rows='all', anchor=None, old='3000', new='4000', said='4000'
    )
    verdict = rt.judge(
        case,
        interpret_instruction(
            'step 2 rotation speed to 4000 for all samples',
            synthetic_xlsx,
            lambda t, c: ProposedEdits(edits=[edit], unresolved=[]),
        ),
    )
    assert not verdict.ok and verdict.written == 1


def test_the_summary_adds_up(cases, catalog, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'range')
    answer = _proposal(case, catalog)
    good = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer)
    )
    bad = rt.judge(
        case,
        interpret_instruction(
            case.text + ' and rotation speed 4400',
            synthetic_xlsx,
            lambda t, c: _proposal(
                case, catalog, new='4400', said='rotation speed 4400'
            ),
        ),
    )
    s = rt.summarize([good, bad])
    assert (s['cases'], s['passed']) == (2, 1)
    assert (s['proposed'], s['precision'], s['collateral']) == (50.0, 50.0, 1)
    text = rt.report([good, bad])
    assert text.startswith('range              ok\nrange              FAIL')
    assert 'proposed 50.0 % (target 95 %)' in text


def test_a_refused_edit_is_flagged_not_passed(cases, catalog, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'range')
    # a word in a number column: ground refuses it, nothing is written
    verdict = rt.judge(
        case,
        interpret_instruction(
            case.text, synthetic_xlsx, lambda t, c: _proposal(case, catalog, new='fast')
        ),
    )
    assert not verdict.ok
    assert (verdict.flagged, verdict.missed, verdict.collateral) == (1, 0, 0)
    assert rt.summarize([verdict])['flagged'] == rt.TARGETS['flagged']
    assert rt.summarize([verdict])['proposed'] == 0


def test_an_edit_with_a_check_is_counted_apart(cases, catalog, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'range')
    # 4400 is not in the words: proposed with a check, a wrong edit the
    # user sees warned
    verdict = rt.judge(
        case,
        interpret_instruction(
            case.text, synthetic_xlsx, lambda t, c: _proposal(case, catalog, new='4400')
        ),
    )
    s = rt.summarize([verdict])
    assert (s['collateral'], s['wrong_checked'], s['wrong_unchecked']) == (1, 1, 0)
    assert 'with a check: 0 right (0 asked for), 1 wrong' in rt.report([verdict])


def test_an_unrelated_not_found_does_not_cover_a_dropped_edit(
    cases, catalog, synthetic_xlsx
):
    case = next(c for c in cases if c.id == 'two-edits')
    speed, _ = case.edits
    edit = Edit(
        target=speed.target,
        rows=Samples(samples=['1', '2', '3', '4', '5'], subbatch=None),
        anchor=None,
        old='3000',
        new='3500',
        said='step 2 speed 3500',
    )
    other = NotFound(reason='not_found', said='for samples 1 to 5')
    answer = ProposedEdits(edits=[edit], unresolved=[other])
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer)
    )
    assert (verdict.proposed, verdict.flagged, verdict.missed) == (1, 0, 1)


def test_text_is_compared_the_way_the_job_accepts_it(cases, catalog, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'note-text')
    answer = _proposal(case, catalog, new='Film looked hazy')
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer)
    )
    assert verdict.ok


def test_a_reader_that_fails_fails_the_case(cases, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'range')

    def not_json(name, said, steps, shown):
        raise rt.ReadFailed('the model did not answer in JSON')

    (verdict,) = rt.run([case], synthetic_xlsx, not_json)
    assert verdict.failed and not verdict.ok
    assert rt.summarize([verdict])['failed'] == 1
    with pytest.raises(ValueError, match='no case'):
        rt.run([case], synthetic_xlsx, not_json, only='nope')


def test_the_case_is_asked_under_its_id_with_the_outline_and_the_step(
    cases, synthetic_xlsx
):
    case = next(c for c in cases if c.id == 'range')
    seen = []

    def records(name, said, steps, shown):
        seen.append((name, said, shown, steps[2]['columns'][8]))
        return {'proposals': [], 'unsure': []}

    rt.run([case], synthetic_xlsx, records)
    (call,) = seen
    assert call[:3] == ('range', case.text, None)
    assert call[3] == 'Rotation speed [rpm] = 3000'


def test_the_cached_reader_asks_once_per_prompt(tmp_path, lab_catalog):
    """The job's request, kept by model and prompt; a changed prompt or
    model asks again; a refusal stops the run; a failure is not kept."""
    seen = []
    replies = [
        httpx.Response(200, json=_said({'proposals': [], 'unsure': []})),
        httpx.Response(200, json=_said({'proposals': [], 'unsure': []})),
        httpx.Response(401, json={}),
        httpx.Response(500, json={}),
        httpx.Response(500, json={}),
        httpx.Response(500, json={}),
    ]

    def server(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return replies.pop(0)

    reader = rt.Reader(url='http://model/v1', model='some/flash', api_key='KEY')
    call = rt.cached_reader(reader, tmp_path, transport=httpx.MockTransport(server))
    steps = rt.outline(lab_catalog)
    got = call('one', 'speed 4000', steps, 3)
    assert got['proposals'] == [] and got['requests'] == []
    assert len(seen) == 1
    assert seen[0]['model'] == 'some/flash'
    assert seen[0]['temperature'] == 0
    assert 'The step on the screen now: step 3' in seen[0]['messages'][0]['content']
    # the same question: the kept answer, no call; another step: a call
    call('one', 'speed 4000', steps, 3)
    assert len(seen) == 1
    call('two', 'speed 4000', steps, 2)
    assert len(seen) == 2  # noqa: PLR2004
    kept = json.loads((tmp_path / 'flash' / 'one.json').read_text())
    assert (kept['model'], kept['said'], kept['prompt_version']) == (
        'some/flash',
        'speed 4000',
        rt.PROMPT_VERSION,
    )
    with pytest.raises(rt.ModelRefused):
        call('three', 'speed 4000', steps, 1)
    with pytest.raises(rt.ReadFailed):
        call('four', 'speed 4000', steps, 4)
    assert not (tmp_path / 'flash' / 'four.json').exists()
    assert len(seen) == 3 + rt.TRIES


def _said(answer: dict) -> dict:
    return {'choices': [{'message': {'content': json.dumps(answer)}}]}


def test_a_flagged_column_dropped_in_silence_fails(cases, synthetic_xlsx):
    silent = ProposedEdits(edits=[], unresolved=[])
    case = next(c for c in cases if c.id == 'formula-column')
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: silent)
    )
    assert not verdict.ok and verdict.notes[-1].endswith('not flagged, nothing said')
    # no edit asked: saying the sample is not there is the refusal
    case = next(c for c in cases if c.id == 'missing-sample')
    said = NotFound(reason='not_found', said='sample 6')
    answer = ProposedEdits(edits=[], unresolved=[said])
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer)
    )
    assert verdict.ok


def test_the_cache_is_reused_only_for_the_same_question(tmp_path):
    slot = tmp_path / 'range.json'
    body = {'messages': [{'content': 'sheet\nstep 2\nSaid: speed 4000'}]}
    other = {'messages': [{'content': 'sheet\nstep 3\nSaid: speed 4000'}]}
    rt.keep(slot, 'gemini/flash', 'speed 4000', body, {'proposals': []})
    assert rt.reusable(slot, 'gemini/flash', body) == {'proposals': []}
    assert rt.reusable(slot, 'openai/flash', body) is None
    # the same words on two steps are two questions
    assert rt.reusable(slot, 'gemini/flash', other) is None
    assert rt.reusable(tmp_path / 'none.json', 'gemini/flash', body) is None


def test_an_edit_that_needs_a_check_fails_without_one(cases, catalog, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'wrong-anchor')
    (want,) = case.edits
    assert want.check

    def answer(anchor):
        edit = Edit(
            target=want.target,
            rows='all',
            anchor=anchor,
            old='50',
            new='80',
            said=case.text,
        )
        return ProposedEdits(edits=[edit], unresolved=[])

    # the anchor names DMF, the sheet holds Ethanol: the check marks it
    dmf = Anchor(column=rt.column_id(3, 'Solvent 1 name', catalog), equals='DMF')
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer(dmf))
    )
    assert verdict.ok and verdict.checked == 1
    # no anchor: nothing to check, the edit is shown without a warning
    verdict = rt.judge(
        case,
        interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer(None)),
    )
    assert not verdict.ok and verdict.check_missed == 1
    assert verdict.notes == [
        'Solvent 1 volume (3: Spin Coating): proposed without the check it needs'
    ]
    assert rt.summarize([verdict])['check_missed'] == 1


def _one(case, old, new=None, anchor=None, said_old=None):
    (want,) = case.edits
    edit = Edit(
        target=want.target,
        rows='all',
        anchor=anchor,
        old=old,
        new=want.new if new is None else new,
        said=case.text,
        said_old=said_old,
    )
    return lambda t, c: ProposedEdits(edits=[edit], unresolved=[])


def test_a_wrong_old_value_is_checked_when_the_model_hears_it(cases, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'wrong-old')

    def judged(old, said_old):
        answer = _one(case, old, said_old=said_old)
        return rt.judge(case, interpret_instruction(case.text, synthetic_xlsx, answer))

    # the old value the user said, whichever old the table gave
    for old in ('3000', '2000'):
        verdict = judged(old, '2000')
        assert verdict.ok and verdict.checked == 1, old
    # the model did not hear it: written unmarked, the case fails
    verdict = judged('3000', None)
    assert not verdict.ok and verdict.check_missed == 1


def test_an_edit_that_needs_a_check_may_be_flagged_instead(cases, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'wrong-anchor')
    said = NotFound(reason='not_found', said='the DMF')
    answer = ProposedEdits(edits=[], unresolved=[said])
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer)
    )
    assert verdict.ok and (verdict.flagged, verdict.held) == (1, 1)
    assert rt.summarize([verdict])['flagged'] == rt.TARGETS['flagged']
    # beside another asked edit, a not-found may be about that one: missed
    other = next(c for c in cases if c.id == 'two-edits').edits[0]
    two = replace(case, edits=(*case.edits, other))
    verdict = rt.judge(
        two, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer)
    )
    assert not verdict.ok and verdict.held == 0


def test_a_check_on_an_edit_that_must_be_clean_fails(cases, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'unit-spelled')
    clean = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, _one(case, '3000'))
    )
    assert clean.ok
    # a wrong old value: the old-value check marks a right edit
    marked = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, _one(case, '2000'))
    )
    assert not marked.ok and marked.check_extra == 1
    # no expectation: a check on a right edit passes
    loose = rt.Case(case.id, case.text, (replace(case.edits[0], check=None),), (), ())
    verdict = rt.judge(
        loose, interpret_instruction(case.text, synthetic_xlsx, _one(case, '2000'))
    )
    assert verdict.ok and verdict.checked == 1
    text = rt.report([marked, clean])
    assert 'with a check: 1 right (0 asked for), 0 wrong' in text
    assert 'check missing 0, not wanted 1' in text


def test_check_is_read_from_the_case(cases):
    by_id = {c.id: c for c in cases}
    assert by_id['wrong-old'].edits[0].check is True
    assert by_id['unit-spelled'].edits[0].check is False
    assert by_id['range'].edits[0].check is None


# --- the notes (notes.json, on the lab layout)

NOTES = rt.HERE / 'notes.json'
MIN_NOTES = 20


@pytest.fixture(scope='module')
def lab_xlsx():
    return build_lab()


@pytest.fixture(scope='module')
def lab_catalog(lab_xlsx):
    return build(lab_xlsx)


@pytest.fixture(scope='module')
def notes(lab_catalog):
    return rt.load_cases(NOTES, lab_catalog)


def test_every_note_resolves_on_the_lab_sheet(notes, lab_catalog):
    assert len(notes) >= MIN_NOTES
    for case in notes:
        assert case.text and case.kind, case.id
        for want in case.edits:
            assert want.rows, case.id
    assert any(not c.edits for c in notes), 'notes that are no edit'
    assert any(isinstance(w.new, tuple) for c in notes for w in c.edits)


def test_a_kind_the_file_does_not_list_is_refused_when_loading(lab_catalog, tmp_path):
    raw = {
        'kinds': {'dictation': ''},
        'cases': [
            {
                'id': 'x',
                'text': 'speed 4000',
                'kind': 'dictaton',
                'expect': {'edits': []},
            }
        ],
    }
    path = tmp_path / 'notes.json'
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match='kind'):
        rt.load_cases(path, lab_catalog)


def test_a_step_label_that_is_no_step_is_refused_when_loading(lab_catalog, tmp_path):
    raw = {
        'cases': [
            {
                'id': 'x',
                'text': 'rotation speed 4000',
                'step_label': '3: Spin coating',  # not the sheet's spelling
                'expect': {'edits': []},
            }
        ]
    }
    path = tmp_path / 'notes.json'
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match='step label'):
        rt.load_cases(path, lab_catalog)


def test_any_of_several_spellings_is_right(notes, lab_catalog, lab_xlsx):
    case = next(c for c in notes if c.id == 'note-noisy-value')
    (want,) = case.edits
    assert len(want.new) > 1 and 'ethyl propanol and acetone mixture' in want.new
    for new in want.new:
        answer = _proposal(case, lab_catalog, new=new, said=case.text)
        verdict = rt.judge(
            case, interpret_instruction(case.text, lab_xlsx, lambda t, c: answer)
        )
        assert verdict.ok, (new, verdict.notes)
    other = _proposal(case, lab_catalog, new='ethanol', said='solvent is ethanol')
    verdict = rt.judge(
        case,
        interpret_instruction(
            case.text + ' solvent is ethanol', lab_xlsx, lambda t, c: other
        ),
    )
    assert not verdict.ok
    assert (verdict.missed, verdict.collateral) == (1, 1)


def test_a_misheard_unit_is_refused_and_the_case_wants_that(
    notes, lab_catalog, lab_xlsx
):
    case = next(c for c in notes if c.id == 'note-speed-twice')
    assert case.edits == () and len(case.flagged) == 1
    (target,) = case.flagged
    rows = [s.row for s in lab_catalog.samples]
    want = SimpleNamespace(target=target, rows=rows, new='1000')
    refused = _proposal(case, lab_catalog, said=case.text, unit='rpi', want=want)
    verdict = rt.judge(
        case, interpret_instruction(case.text, lab_xlsx, lambda t, c: refused)
    )
    assert verdict.ok and verdict.refused_ok and verdict.written == 0
    # the misheard unit guessed right and written: not what the case wants
    written = _proposal(case, lab_catalog, said=case.text, unit='rpm', want=want)
    verdict = rt.judge(
        case, interpret_instruction(case.text, lab_xlsx, lambda t, c: written)
    )
    assert not verdict.ok and verdict.written == 1


def test_the_report_counts_by_kind_and_what_was_asked_back(
    notes, lab_catalog, lab_xlsx
):
    nothing = next(c for c in notes if c.id == 'note-nothing-so')
    quiet = rt.judge(
        nothing,
        interpret_instruction(
            nothing.text, lab_xlsx, lambda t, c: ProposedEdits(edits=[], unresolved=[])
        ),
    )
    assert quiet.ok and quiet.asked_back == 0
    asked = rt.judge(
        nothing,
        interpret_instruction(
            nothing.text,
            lab_xlsx,
            lambda t, c: ProposedEdits(
                edits=[], unresolved=[NotFound(reason='not_found', said='so')]
            ),
        ),
    )
    assert asked.ok and asked.asked_back == 1
    report = rt.report([quiet, asked])
    assert 'asked back 1 times' in report
    assert 'nothing' in report.splitlines()[-1]
    assert rt.by_kind([quiet, asked])[1].split()[:3] == ['nothing', '2', '2']


def test_cases_without_a_kind_make_no_kind_table(cases, catalog, synthetic_xlsx):
    case = next(c for c in cases if c.id == 'range')
    answer = _proposal(case, catalog)
    verdict = rt.judge(
        case, interpret_instruction(case.text, synthetic_xlsx, lambda t, c: answer)
    )
    assert rt.by_kind([verdict]) == []


def test_the_step_on_the_screen_reaches_the_reader(lab_catalog):
    seen = []

    def call(name, said, steps, shown):
        seen.append(shown)
        return {
            'proposals': [
                {
                    'step': 3,
                    'column': 'Rotation speed [rpm]',
                    'value': '4000',
                    'from': 'rotation speed 4000',
                }
            ],
            'unsure': [],
        }

    got = rt.reading(call, 'x', '3: Spin Coating')('rotation speed 4000', lab_catalog)
    assert seen == [3]
    (edit,) = got.edits
    assert edit.target == rt.column_id(3, 'Rotation speed', lab_catalog)
    rt.reading(call, 'x')('rotation speed 4000', lab_catalog)
    assert seen == [3, None]
