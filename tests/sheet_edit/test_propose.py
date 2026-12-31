"""From the reader's proposals to edits: the outline with values, the
column and step named, the samples, the anchor found in the sheet or in
the note itself."""

import pytest
from synthetic_sheet import build as synthetic
from synthetic_sheet import build_lab, edited, letter

from sand.sheet_edit.catalog import build
from sand.sheet_edit.checks.rows import resolve_rows
from sand.sheet_edit.edits import (
    Ambiguous,
    Anchor,
    NotFound,
    Range,
    Samples,
    Unsure,
    Where,
)
from sand.sheet_edit.propose import (
    PROPOSE_VERSION,
    known_step,
    outline,
    proposed,
    shown_position,
)
from sand.sheet_edit.render import EMPTY


@pytest.fixture(scope='module')
def catalog():
    return build(synthetic())


@pytest.fixture(scope='module')
def lab():
    return build(build_lab())


def proposal(**fields):
    return {'value': '1', 'from': 'x', **fields}


def one(catalog, **fields):
    made = proposed({'proposals': [proposal(**fields)], 'unsure': []}, catalog)
    assert len(made.edits) + len(made.unresolved) == 1
    return (made.edits or made.unresolved)[0]


def column_id(catalog, step, header):
    return next(
        c.id
        for c in catalog.columns
        if c.column.section.label == step and c.column.header == header
    ).__str__()


def test_the_outline_carries_values_per_column(catalog):
    steps = outline(catalog)
    assert [s['position'] for s in steps] == list(range(9))
    info, *rest = steps
    assert (info['title'], info['sub']) == ('Experiment Info', [])
    assert 'Nomad ID = (formula)' in info['columns']
    assert (
        'Variation = 10min (samples 1–3) / 20min (samples 4–5, 7) / 10min-hot (samples 8–10) / 20min-hot (samples 11–13)'
        in info['columns']
    )
    assert 'Sample = varies: 12 values' in info['columns']
    spin = rest[1]
    assert spin['title'] == 'Spin Coating'
    assert 'Rotation speed [rpm] = 3000' in spin['columns']
    assert f'Solvent 1 volume [uL] = {EMPTY}' in spin['columns']
    assert (
        'Substrate temperature [°C] = 120 (samples 1–5, 7) / 115 (samples 8–13)'
        in rest[4]['columns']
    )


def test_the_step_on_the_screen_is_its_position(catalog):
    assert shown_position('3: Spin Coating', catalog) == 3  # noqa: PLR2004
    assert shown_position('Experiment Info', catalog) == 0
    assert shown_position('', catalog) is None
    assert shown_position('3: spin coating', catalog) is None
    assert known_step('3: Spin Coating', catalog) == '3: Spin Coating'
    assert known_step('third', catalog) == ''
    assert PROPOSE_VERSION.startswith('propose-')


def test_a_proposal_names_its_column_with_or_without_the_unit(catalog):
    speed = column_id(catalog, '2: Spin Coating', 'Rotation speed [rpm]')
    edit = one(
        catalog, step=2, column='Rotation speed', value='4000', unit='rpm', old='3000'
    )
    assert (edit.target, edit.rows, edit.old, edit.new, edit.unit) == (
        speed,
        'all',
        '3000',
        '4000',
        'rpm',
    )
    assert edit.said == 'x' and edit.anchor is None
    assert one(catalog, step=2, column='rotation speed [RPM]').target == speed
    assert one(catalog, step='info', column='Batch').target == column_id(
        catalog, 'Experiment Info', 'Batch'
    )
    # an empty cell shown is no old value
    assert one(catalog, step=2, column='Solvent 1 volume', old=EMPTY).old is None
    assert one(catalog, step=2, column='Solvent 1 volume', old='null').old is None


def test_a_column_or_step_the_sheet_does_not_have_is_not_found(catalog):
    assert one(catalog, step=2, column='Pressure') == NotFound(
        reason='not_found', said='x'
    )
    assert one(catalog, step=12, column='Rotation speed') == NotFound(
        reason='not_found', said='x'
    )
    # a step named by its type only is no step
    assert one(catalog, step=1, column='Rotation speed') == NotFound(
        reason='not_found', said='x'
    )


def test_the_samples_named_become_the_rows(catalog):
    def rows(samples):
        return one(catalog, step=2, column='Rotation speed', samples=samples).rows

    assert rows(None) == 'all'
    assert rows({'all': True}) == 'all'
    assert rows({'numbers': [4, 5]}) == Samples(samples=['4', '5'], subbatch=None)
    assert rows({'numbers': ['A1']}) == Samples(samples=['A1'], subbatch=None)
    assert rows({'ranges': [[4, 8]]}) == Range(first='4', last='8', subbatch=None)
    # a mix is spelled out, in the sheet's labels (no sample 6)
    assert rows({'numbers': [1], 'ranges': [[4, 8]]}) == Samples(
        samples=['1', '4', '5', '7', '8'], subbatch=None
    )
    assert rows({'first': 2}) == Samples(samples=['1', '2'], subbatch=None)
    assert rows({'last': 2}) == Samples(samples=['12', '13'], subbatch=None)
    variation = column_id(catalog, 'Experiment Info', 'Variation')
    where = {'column': 'Variation', 'value': '20min', 'step': 'info'}
    assert rows({'where': where}) == Where(where=variation, equals='20min')
    # the group's column in the proposal's own step
    speed = column_id(catalog, '2: Spin Coating', 'Rotation speed [rpm]')
    assert rows({'where': {'column': 'Rotation speed', 'value': '3000'}}) == Where(
        where=speed, equals='3000'
    )
    assert isinstance(
        one(
            catalog,
            step=2,
            column='Rotation speed',
            samples={'where': {'column': 'Nope', 'value': '1'}},
        ),
        NotFound,
    )


@pytest.fixture(scope='module')
def two_subbatches(synthetic_xlsx):
    """The synthetic sheet with its last six samples as subbatch 1,
    labelled 1 to 6 again."""
    subbatch, sample = (
        letter('Experiment Info', 'Subbatch'),
        letter('Experiment Info', 'Sample'),
    )

    def second(ws):
        for i, r in enumerate(range(9, 15)):
            ws[f'{subbatch}{r}'] = 1
            ws[f'{sample}{r}'] = i + 1

    return build(edited(synthetic_xlsx, second))


def test_the_samples_stay_within_the_subbatch_named(two_subbatches):
    catalog = two_subbatches
    assert catalog.needs_subbatch

    def rows(samples):
        return one(catalog, step=2, column='Rotation speed', samples=samples).rows

    second = [s.label for s in catalog.samples if s.subbatch == '1']
    assert second == ['1', '2', '3', '4', '5', '6']
    # "all of subbatch 1", or the subbatch alone: its samples, not every row
    assert rows({'all': True, 'subbatch': '1'}) == Samples(samples=second, subbatch='1')
    assert rows({'subbatch': '1'}) == Samples(samples=second, subbatch='1')
    assert rows({'all': True}) == 'all'
    # first and last count within the subbatch
    assert rows({'first': 2, 'subbatch': '1'}) == Samples(
        samples=['1', '2'], subbatch='1'
    )
    assert rows({'last': 1, 'subbatch': '0'}) == Samples(samples=['7'], subbatch='0')
    assert rows({'ranges': [[1, 2]], 'subbatch': '1'}) == Range(
        first='1', last='2', subbatch='1'
    )
    # a value and a subbatch at once, or a subbatch the sheet lacks: refused
    where = {'column': 'Variation', 'value': '20min', 'step': 'info'}
    assert isinstance(
        one(
            catalog,
            step=2,
            column='Rotation speed',
            samples={'where': where, 'subbatch': '1'},
        ),
        NotFound,
    )
    assert isinstance(
        one(catalog, step=2, column='Rotation speed', samples={'subbatch': '9'}),
        NotFound,
    )


def test_a_range_in_a_mix_covers_the_same_rows_as_a_range_alone(synthetic_xlsx):
    """Samples out of order in the sheet (1, 3, 2, ...): "1 to 3" is the
    sheet's rows from 1 to 3, also next to other samples named."""
    sample = letter('Experiment Info', 'Sample')

    def swapped(ws):
        ws[f'{sample}4'], ws[f'{sample}5'] = 3, 2

    catalog = build(edited(synthetic_xlsx, swapped))
    assert [s.label for s in catalog.samples][:4] == ['1', '3', '2', '4']

    def rows(samples):
        return one(catalog, step=2, column='Rotation speed', samples=samples).rows

    alone, _ = resolve_rows(rows({'ranges': [[1, 3]]}), catalog)
    mixed, _ = resolve_rows(rows({'ranges': [[1, 3]], 'numbers': [5]}), catalog)
    assert set(mixed) == set(alone) | {catalog.samples[4].row}
    assert rows({'ranges': [[1, 3]], 'numbers': [5]}) == Samples(
        samples=['5', '1', '3'], subbatch=None
    )
    # a range the sheet cannot expand is refused, in a mix too
    assert isinstance(
        one(
            catalog,
            step=2,
            column='Rotation speed',
            samples={'ranges': [[1, 99]], 'numbers': [5]},
        ),
        NotFound,
    )


def test_the_anchor_finds_the_numbered_column_that_holds_the_value(lab):
    # step 1 of the lab sheet: Solvent 1 Acetone, Solvent 2 IPA
    time_2 = column_id(lab, '1: Cleaning UV-Ozone', 'Time 2 [s]')
    solvent_2 = column_id(lab, '1: Cleaning UV-Ozone', 'Solvent 2')
    edit = one(
        lab,
        step=1,
        column='Time 1',
        value='300',
        anchor={'column': 'Solvent 1', 'value': 'ipa'},
    )
    assert edit.target == time_2
    assert edit.anchor == Anchor(column=solvent_2, equals='ipa')
    # a value no solvent holds
    assert isinstance(
        one(
            lab, step=1, column='Time 1', anchor={'column': 'Solvent 1', 'value': 'DMF'}
        ),
        NotFound,
    )
    # held by two: ambiguous between the two times
    both = {'column': 'Solvent 1', 'value': 'Acetone'}
    made = proposed(
        {
            'proposals': [
                proposal(step=1, column='Solvent 2', value='Acetone'),
                proposal(step=1, column='Time 1', anchor=both),
            ],
            'unsure': [],
        },
        lab,
    )
    assert len(made.edits) == 1
    (item,) = made.unresolved
    assert isinstance(item, Ambiguous) and item.said == 'x'
    time_1 = column_id(lab, '1: Cleaning UV-Ozone', 'Time 1 [s]')
    assert set(item.candidates) == {time_1, time_2}


def test_the_anchor_may_be_set_by_the_same_note(lab):
    solvent_2 = column_id(lab, '1: Cleaning UV-Ozone', 'Solvent 2')
    time_2 = column_id(lab, '1: Cleaning UV-Ozone', 'Time 2 [s]')
    made = proposed(
        {
            'proposals': [
                {
                    'step': 1,
                    'column': 'Solvent 2',
                    'value': 'DMSO',
                    'from': 'solvent two is DMSO',
                },
                {
                    'step': 1,
                    'column': 'Time 1',
                    'value': '300',
                    'anchor': {'column': 'Solvent 1', 'value': 'DMSO'},
                    'from': 'the time of the DMSO is 300',
                },
            ],
            'unsure': [],
        },
        lab,
    )
    first, second = made.edits
    assert (first.target, first.new) == (solvent_2, 'DMSO')
    # found in the note, not in the sheet: no anchor for the checks
    assert (second.target, second.anchor, second.new) == (time_2, None, '300')


def test_the_anchor_set_by_the_same_note_is_found_whatever_its_case(lab):
    time_2 = column_id(lab, '1: Cleaning UV-Ozone', 'Time 2 [s]')
    made = proposed(
        {
            'proposals': [
                {
                    'step': 1,
                    'column': 'Solvent 2',
                    'value': 'Ethanol',
                    'from': 'solvent two is ethanol',
                },
                {
                    'step': 1,
                    'column': 'Time 1',
                    'value': '300',
                    'anchor': {'value': 'ethanol'},
                    'from': 'ethanol time is 300',
                },
            ],
            'unsure': [],
        },
        lab,
    )
    assert made.unresolved == []
    assert made.edits[1].target == time_2


def test_an_earlier_edit_anchors_only_the_rows_it_covers(lab):
    """Solvent 2 set to DMSO for sample 1 does not make sample 2's time
    "the time of the DMSO": sample 2 still holds IPA."""
    made = proposed(
        {
            'proposals': [
                {
                    'step': 1,
                    'column': 'Solvent 2',
                    'value': 'DMSO',
                    'samples': {'numbers': [1]},
                    'from': 'solvent two is DMSO for sample 1',
                },
                {
                    'step': 1,
                    'column': 'Time 1',
                    'value': '300',
                    'samples': {'numbers': [2]},
                    'anchor': {'column': 'Solvent 1', 'value': 'DMSO'},
                    'from': 'the time of the DMSO is 300 for sample 2',
                },
                {
                    'step': 1,
                    'column': 'Time 1',
                    'value': '300',
                    'samples': {'numbers': [1]},
                    'anchor': {'column': 'Solvent 1', 'value': 'DMSO'},
                    'from': 'the time of the DMSO is 300 for sample 1',
                },
            ],
            'unsure': [],
        },
        lab,
    )
    assert [type(u).__name__ for u in made.unresolved] == ['NotFound']
    assert made.unresolved[0].said == 'the time of the DMSO is 300 for sample 2'
    assert [e.said[-8:] for e in made.edits] == ['sample 1', 'sample 1']
    # the same without a column named: found by value, the rows checked too
    by_value = proposed(
        {
            'proposals': [
                {
                    'step': 9,
                    'column': 'Layer type',
                    'value': 'Zz',
                    'samples': {'numbers': [1]},
                    'from': 'a',
                },
                {
                    'step': 9,
                    'column': 'Thickness',
                    'value': '1',
                    'samples': {'numbers': [2]},
                    'anchor': {'value': 'Zz'},
                    'from': 'b',
                },
            ],
            'unsure': [],
        },
        lab,
    )
    assert isinstance(by_value.unresolved[0], NotFound)


def test_an_anchor_on_a_column_without_numbers_is_kept_for_the_checks(lab):
    material = column_id(lab, '9: Evaporation', 'Material name')
    edit = one(
        lab,
        step=9,
        column='Thickness',
        value='100',
        anchor={'column': 'Material name', 'value': 'Cu'},
    )
    assert edit.anchor == Anchor(column=material, equals='Cu')
    # an anchor column the step does not have is found by its value
    by_value = one(lab, step=9, column='Thickness', anchor={'value': 'Cu'})
    assert by_value.anchor == Anchor(column=material, equals='Cu')
    nope = {'column': 'Nope', 'value': 'Cu'}
    assert one(lab, step=9, column='Thickness', anchor=nope).anchor == by_value.anchor
    # ... never dropped: no column holds it, or two do
    assert isinstance(
        one(lab, step=9, column='Thickness', anchor={'value': 'Zz'}), NotFound
    )
    layer = column_id(lab, '9: Evaporation', 'Layer type')
    two = proposed(
        {
            'proposals': [
                {'step': 9, 'column': 'Layer type', 'value': 'Cu', 'from': 'a'},
                proposal(step=9, column='Thickness', anchor={'value': 'Cu'}),
            ],
            'unsure': [],
        },
        lab,
    )
    (item,) = two.unresolved
    assert isinstance(item, Ambiguous)
    assert set(item.candidates) == {material, layer}
    # one numbered column holds the value: the numbered flow, by value
    time_2 = column_id(lab, '1: Cleaning UV-Ozone', 'Time 2 [s]')
    assert one(lab, step=1, column='Time 1', anchor={'value': 'IPA'}).target == time_2


def test_the_unsure_become_unresolved_items(catalog):
    made = proposed(
        {
            'proposals': [],
            'unsure': [{'from': 'the time is 10', 'why': 'steps 2 and 6 have it'}],
        },
        catalog,
    )
    assert made.edits == []
    assert made.unresolved == [
        Unsure(reason='unsure', said='the time is 10', why='steps 2 and 6 have it')
    ]
