import datetime

import pytest
from synthetic_sheet import edited, letter, with_formula_results

from sand.sheet_edit.catalog import build
from sand.sheet_edit.checks.base import Refusal, same_value
from sand.sheet_edit.checks.rows import resolve_rows, sample_by_label
from sand.sheet_edit.checks.sample_words import said_samples
from sand.sheet_edit.edits import Anchor, Edit, Range, Samples, Where
from sand.sheet_edit.ground import Grounded, Refused, ground

INFO = 'Experiment Info'
SPEED, VARIATION, DEPOSITION, SUBSTRATE, NOTES = 'C025', 'C007', 'C056', 'C055', 'C029'
DATE, AREA, TIME, ANNEAL_TIME = 'C001', 'C008', 'C026', 'C027'
CLEAN_SOLVENT_1, CLEAN_TIME_1, CLEAN_SOLVENT_2, CLEAN_TIME_2 = (
    'C010',
    'C011',
    'C013',
    'C014',
)
VOLUME_3 = 'C034'  # 3: Spin Coating, Solvent 1 volume [uL], 50
ALL_ROWS = tuple(range(3, 15))  # samples 1-5, 7-13


def confidence(result) -> str:
    """low: a check or a doubt; medium: notes; high: neither."""
    if result.checks or result.doubts:
        return 'low'
    return 'medium' if result.notes else 'high'


@pytest.fixture(scope='module')
def catalog(synthetic_xlsx):
    return build(synthetic_xlsx)


@pytest.fixture(scope='module')
def two_subbatches(synthetic_xlsx):
    subbatch, sample = letter(INFO, 'Subbatch'), letter(INFO, 'Sample')

    def change(ws):  # rows 9-14 become subbatch 1, samples 1-6
        for i, r in enumerate(range(9, 15)):
            ws[f'{subbatch}{r}'] = 1
            ws[f'{sample}{r}'] = i + 1

    return build(edited(synthetic_xlsx, change))


@pytest.fixture(scope='module')
def split(synthetic_xlsx):
    subbatch = letter(INFO, 'Subbatch')

    def change(ws):  # samples 8-13 become subbatch 1, numbers stay unique
        for r in range(9, 15):
            ws[f'{subbatch}{r}'] = 1

    return build(edited(synthetic_xlsx, change))


@pytest.fixture(scope='module')
def prefixed(synthetic_xlsx):
    sample = letter(INFO, 'Sample')

    def change(ws):  # labels s_1..s_5, s_7..s_13
        for r in range(3, 15):
            ws[f'{sample}{r}'] = f's_{ws[f"{sample}{r}"].value}'

    return build(edited(synthetic_xlsx, change))


@pytest.fixture(scope='module')
def words(synthetic_xlsx):
    sample = letter(INFO, 'Sample')
    names = ['A', 'B', 'C', 'D', 'E', 'ref', 'hot', 'cold', 'Ctrl', 'Ctrl-2', 'x', 'K']

    def change(ws):
        for r, name in zip(range(3, 15), names, strict=True):
            ws[f'{sample}{r}'] = name

    return build(edited(synthetic_xlsx, change))


@pytest.fixture(scope='module')
def acceleration(synthetic_xlsx):
    def change(ws):  # the lab's sheet has an rpm/s column
        ws[f'{letter("7: Spin Coating", "Rotation time [s]")}2'] = (
            'Acceleration [rpm/s]'
        )

    return build(edited(synthetic_xlsx, change))


def edit(target=SPEED, rows='all', **fields):
    fields = {
        'anchor': None,
        'old': '3000',
        'new': '4000',
        'said': 'spin coating 2 speed 4000',
        **fields,
    }
    return Edit(target=target, rows=rows, **fields)


def samples(*labels, subbatch=None):
    return Samples(samples=list(labels), subbatch=subbatch)


def between(first, last, subbatch=None):
    return Range(first=first, last=last, subbatch=subbatch)


def refused(result) -> str:
    assert isinstance(result, Refused), result
    return ' | '.join(result.reasons)


def checked(result) -> str:
    """A word check found something: proposed, with the checks shown."""
    assert isinstance(result, Grounded) and result.checks, result
    return ' | '.join(result.checks)


# --- W writable ---------------------------------------------------------------


def test_a_formula_column_is_refused_naming_what_to_edit_instead(catalog):
    why = refused(ground(edit(target=DEPOSITION, said='deposition time 3000'), catalog))
    assert why == (
        'Deposition Time [s] (5: Close Space Sublimation) is calculated by a '
        'formula from Variation; edit Variation instead'
    )


# --- R rows -------------------------------------------------------------------


def test_all_means_every_sample_row(catalog):
    result = ground(edit(), catalog)
    assert isinstance(result, Grounded)
    assert (result.rows, result.unchanged, result.notes, result.status) == (
        ALL_ROWS,
        (),
        (),
        'ok',
    )


def test_listed_samples_in_sheet_order(catalog):
    result = ground(
        edit(rows=samples('7', '1', '3'), said='speed 4000 for samples 1, 3 and 7'),
        catalog,
    )
    assert result.rows == (3, 5, 8)


def test_a_range_is_expanded_by_code_and_a_gap_is_reported(catalog):
    result = ground(
        edit(rows=between('4', '8'), said='speed 4000 for samples 4 to 8'), catalog
    )
    assert result.rows == (6, 7, 8, 9)  # samples 4, 5, 7, 8: there is no 6
    assert result.notes == ('samples 4 to 8: no sample 6, applied to 4 samples',)


def test_a_range_without_a_gap_has_no_note(catalog):
    result = ground(
        edit(rows=between('1', '5'), said='speed 4000 for samples 1 to 5'), catalog
    )
    assert (result.rows, result.notes) == ((3, 4, 5, 6, 7), ())


def test_a_backwards_range_is_refused(catalog):
    why = refused(ground(edit(rows=between('8', '4'), said='samples 8 to 4'), catalog))
    assert why == 'samples 8 to 4: 8 comes after 4 in the sheet'


def test_sample_by_label_finds_the_row(catalog, two_subbatches):
    found = sample_by_label(catalog, '7', None)
    assert (found.row, found.label) == (8, '7')  # row 8: there is no sample 6
    found = sample_by_label(two_subbatches, '1', '1')
    assert (found.row, found.label, found.subbatch) == (9, '1', '1')


@pytest.mark.parametrize(
    ('label', 'subbatch', 'why'),
    [
        ('8', None, 'there is no sample 8'),
        ('7', '1', 'there is no sample 7 in subbatch 1'),  # 7 is in subbatch 0 only
        ('1', '5', 'there is no subbatch 5'),
        ('1', None, 'sample 1 is in subbatches 0, 1: say which one'),
    ],
)
def test_sample_by_label_refusals(two_subbatches, label, subbatch, why):
    with pytest.raises(Refusal, match=f'^{why}$'):
        sample_by_label(two_subbatches, label, subbatch)


@pytest.mark.parametrize(
    ('spec', 'rows', 'notes'),
    [
        ('all', ALL_ROWS, ()),
        (Samples(samples=['7', '1', '1'], subbatch=None), (3, 8), ()),
        (Range(first='1', last='3', subbatch=None), (3, 4, 5), ()),
        (
            Range(first='5', last='8', subbatch=None),
            (7, 8, 9),
            ('samples 5 to 8: no sample 6, applied to 3 samples',),
        ),
        (Where(where=VARIATION, equals='20min'), (6, 7, 8), ()),
    ],
)
def test_resolve_rows(catalog, spec, rows, notes):
    assert resolve_rows(spec, catalog) == (rows, notes)


def test_a_missing_sample_is_refused(catalog):
    assert refused(ground(edit(rows=samples('6'), said='sample 6'), catalog)) == (
        'there is no sample 6'
    )
    assert refused(
        ground(edit(rows=between('1', '6'), said='samples 1 to 6'), catalog)
    ) == ('there is no sample 6')


def test_where_matches_the_value_exactly(catalog):
    # '20min' is not '20min-hot'
    result = ground(
        edit(
            rows=Where(where=VARIATION, equals='20min'),
            said='speed 4000 where variation is 20min',
        ),
        catalog,
    )
    assert result.rows == (6, 7, 8)  # samples 4, 5, 7


def test_where_with_no_match_lists_what_the_column_holds(catalog):
    why = refused(
        ground(
            edit(rows=Where(where=VARIATION, equals='30min'), said='variation 30min'),
            catalog,
        )
    )
    assert why == (
        "no sample has Variation (Experiment Info) = '30min'; "
        "it holds '10min', '20min', '10min-hot', '20min-hot'"
    )


def test_where_empty_selects_the_empty_cells(catalog):
    result = ground(
        edit(
            rows=Where(where=NOTES, equals=None),
            said='speed 4000 where notes are empty',
        ),
        catalog,
    )
    assert result.rows == ALL_ROWS


# --- subbatches ---------------------------------------------------------------


def test_a_label_in_two_subbatches_needs_the_subbatch(two_subbatches):
    why = refused(
        ground(edit(rows=samples('1'), said='speed 4000 for sample 1'), two_subbatches)
    )
    assert why == 'sample 1 is in subbatches 0, 1: say which one'


def test_a_named_subbatch_picks_the_row(two_subbatches):
    result = ground(
        edit(
            rows=samples('1', subbatch='1'),
            said='speed 4000 for sample 1 of subbatch 1',
        ),
        two_subbatches,
    )
    assert result.rows == (9,)


def test_a_range_stays_inside_its_subbatch(two_subbatches):
    result = ground(
        edit(
            rows=between('1', '3', subbatch='1'),
            said='speed 4000 for samples 1 to 3 of subbatch 1',
        ),
        two_subbatches,
    )
    assert result.rows == (9, 10, 11)


def test_a_different_subbatch_in_the_words_is_checked(two_subbatches):
    why = checked(
        ground(
            edit(
                rows=samples('1', subbatch='1'),
                said='speed 4000 for sample 1 of subbatch 0',
            ),
            two_subbatches,
        )
    )
    assert why == 'you named subbatch 0, not 1'


def test_a_subbatch_the_edit_names_but_the_words_do_not_is_a_doubt(two_subbatches):
    result = ground(
        edit(rows=samples('1', subbatch='1'), said='speed 4000 for sample 1'),
        two_subbatches,
    )
    assert result.rows == (9,)
    assert result.doubts == ('subbatch 1: not named in your words',)
    assert confidence(result) == 'low'


def test_an_unknown_subbatch_is_refused(two_subbatches):
    why = refused(
        ground(
            edit(rows=samples('1', subbatch='5'), said='sample 1 of subbatch 5'),
            two_subbatches,
        )
    )
    assert why == 'there is no subbatch 5'


def test_a_label_in_one_subbatch_needs_no_subbatch(two_subbatches):
    result = ground(
        edit(rows=samples('7'), said='speed 4000 for sample 7'), two_subbatches
    )
    assert result.rows == (8,)  # only subbatch 0 has a sample 7


# --- S sample words -----------------------------------------------------------


def test_naming_samples_but_answering_all_is_checked(catalog):
    why = checked(
        ground(edit(rows='all', said='speed 4000 for samples 1 to 3'), catalog)
    )
    assert why == 'you named samples 1–3, but the edit would apply to all samples'


def test_naming_samples_but_answering_a_condition_is_checked(catalog):
    why = checked(
        ground(
            edit(
                rows=Where(where=VARIATION, equals='10min'),
                said='speed 4000 for samples 1 to 3',
            ),
            catalog,
        )
    )
    assert (
        why
        == 'you named samples 1–3, but the edit would apply to samples chosen by a value'
    )


def test_naming_a_subbatch_but_answering_all_is_checked(two_subbatches, catalog):
    why = checked(
        ground(
            edit(rows='all', said='speed 4000 for all samples of subbatch 1'),
            two_subbatches,
        )
    )
    assert why == (
        'you named subbatch 1, but the edit would apply to all samples of every subbatch'
    )
    # one subbatch in the sheet: naming it changes nothing
    result = ground(
        edit(rows='all', said='speed 4000 for all samples of subbatch 0'), catalog
    )
    assert result.rows == ALL_ROWS


def test_an_unknown_subbatch_in_the_words_is_checked(catalog, two_subbatches):
    said = 'speed 4000 for all samples of subbatch 5'
    assert (
        checked(ground(edit(rows='all', said=said), catalog))
        == 'there is no subbatch 5'
    )
    said = 'speed 4000 for sample 7 of subbatch 5'  # 7 exists, in subbatch 0 only
    why = checked(ground(edit(rows=samples('7'), said=said), two_subbatches))
    assert why == 'there is no subbatch 5'


def test_a_label_in_two_subbatches_names_both(two_subbatches):
    why = checked(
        ground(edit(rows='all', said='speed 4000 for sample 1'), two_subbatches)
    )
    assert why == (
        'you named samples 1 of subbatch 0, 1 of subbatch 1, '
        'but the edit would apply to all samples'
    )


def test_a_partly_named_range_is_checked(catalog):
    why = checked(
        ground(
            edit(rows=between('1', '3'), said='speed 4000 for samples 1 and 2'), catalog
        )
    )
    assert why == 'the edit includes samples 3, which you did not name'


def test_a_named_sample_that_does_not_exist_is_checked(catalog):
    why = checked(
        ground(
            edit(rows=samples('5', '7'), said='speed 4000 for samples 5, 6 and 7'),
            catalog,
        )
    )
    assert why == 'there is no sample 6'


def test_a_sample_without_a_label_is_not_named_by_a_separator(synthetic_xlsx):
    sample = letter(INFO, 'Sample')
    catalog = build(
        edited(synthetic_xlsx, lambda ws: ws.__setitem__(f'{sample}3', None))
    )
    result = ground(edit(rows=samples('2', '3'), said='samples: 2 , 3'), catalog)
    assert result.rows == (4, 5)


def test_a_sample_without_a_label_is_named_by_its_row(synthetic_xlsx):
    sample, nomad_id = letter(INFO, 'Sample'), letter(INFO, 'Nomad ID')
    no_label = edited(synthetic_xlsx, lambda ws: ws.__setitem__(f'{sample}3', None))
    catalog = build(with_formula_results(no_label, {f'{nomad_id}3': 'KIT_Synth_1'}))
    why = checked(ground(edit(rows='all', said='speed 4000 for KIT_Synth_1'), catalog))
    assert why == 'you named samples row 3, but the edit would apply to all samples'


def test_a_leading_zero_is_the_same_number(synthetic_xlsx):
    sample = letter(INFO, 'Sample')
    catalog = build(
        edited(synthetic_xlsx, lambda ws: ws.__setitem__(f'{sample}9', '08'))
    )
    for said in ('sample 8', 'sample 08'):
        assert [s.row for s in said_samples(said, catalog).samples] == [9]


def test_a_range_the_user_did_not_name_is_a_doubt(catalog):
    # code found no sample words: no contradiction, the user confirms once
    result = ground(
        edit(rows=between('1', '3'), said='speed 4000 for the first three samples'),
        catalog,
    )
    assert result.rows == (3, 4, 5)
    assert result.doubts == ('samples 1 to 3: not named in your words',)
    assert confidence(result) == 'low'


def test_a_named_sample_the_edit_leaves_out_is_checked(catalog):
    why = checked(
        ground(
            edit(rows=samples('1', '3'), said='speed 4000 for samples 1, 3 and 7'),
            catalog,
        )
    )
    assert why == 'you named samples 7, which the edit does not include'


def test_a_sample_the_user_did_not_name_is_checked(catalog):
    why = checked(
        ground(edit(rows=samples('1', '7'), said='speed 4000 for sample 1'), catalog)
    )
    assert why == 'the edit includes samples 7, which you did not name'


def test_a_value_right_after_the_list_is_not_a_sample(catalog):
    for said in (
        'samples 1 to 3 4000 rpm',
        'samples 1 to 3 to 4000',
        'samples 1 to 3: 4000',
    ):
        result = ground(edit(rows=between('1', '3'), said=said), catalog)
        assert isinstance(result, Grounded), (said, result)
        assert result.rows == (3, 4, 5), said
    result = ground(
        edit(
            ANNEAL_TIME,
            between('1', '3'),
            old='10',
            new='15',
            unit='minutes',
            said='samples 1 to 3 15 minutes',
        ),
        catalog,
    )
    assert (result.rows, result.value) == ((3, 4, 5), 15)


def test_except_takes_samples_out(catalog):
    said = 'speed 4000 for samples 1 to 7 except 3'
    result = ground(edit(rows=samples('1', '2', '4', '5', '7'), said=said), catalog)
    assert result.rows == (3, 4, 6, 7, 8)
    why = checked(
        ground(edit(rows=samples('1', '2', '3', '4', '5', '7'), said=said), catalog)
    )
    assert why.startswith('you excluded samples 3, but the edit includes them')
    why = checked(ground(edit(rows='all', said='all samples except 3'), catalog))
    assert why == 'you excluded samples 3, but the edit would apply to all samples'
    rest = [s.label for s in catalog.samples if s.label != '3']
    result = ground(edit(rows=samples(*rest), said='all samples except 3'), catalog)
    row_of_3 = sample_by_label(catalog, '3', None).row
    assert result.rows == tuple(r for r in ALL_ROWS if r != row_of_3)


def test_all_samples_of_a_subbatch(two_subbatches):
    result = ground(
        edit(
            rows=between('1', '6', subbatch='1'),
            said='4000 for all samples of subbatch 1',
        ),
        two_subbatches,
    )
    assert result.rows == (9, 10, 11, 12, 13, 14)


def test_a_range_over_two_subbatches_is_one_edit_each(two_subbatches):
    said = 'speed 4000 for samples 1 to 3 of subbatches 0 and 1'
    for subbatch, rows in (('0', (3, 4, 5)), ('1', (9, 10, 11))):
        result = ground(
            edit(rows=between('1', '3', subbatch=subbatch), said=said), two_subbatches
        )
        assert result.rows == rows, subbatch
    assert said_samples(said, two_subbatches).subbatches == ('0', '1')
    assert said_samples("subbatch 1's samples", two_subbatches).subbatches == ('1',)


def test_the_same_samples_in_another_form_are_fine(catalog):
    # the user listed them; the LLM answered a range over the same rows
    result = ground(
        edit(rows=between('1', '3'), said='speed 4000 for samples 1, 2 and 3'), catalog
    )
    assert result.rows == (3, 4, 5)
    result = ground(
        edit(rows=samples('1', '2', '3'), said='speed 4000 for samples 1 to 3'), catalog
    )
    assert result.rows == (3, 4, 5)


def test_a_nomad_id_counts_as_naming_the_sample(synthetic_xlsx):
    nomad_id = letter(INFO, 'Nomad ID')
    catalog = build(
        with_formula_results(synthetic_xlsx, {f'{nomad_id}3': 'KIT_Synth_1'})
    )
    result = ground(
        edit(rows=samples('1'), said='speed 4000 for sample KIT_Synth_1'), catalog
    )
    assert result.rows == (3,)


@pytest.mark.parametrize(
    ('said', 'labels'),
    [
        ('speed 4000 for samples 1-3 and 7', ['1', '2', '3', '7']),
        ('samples 1, 3 and 7 to 9', ['1', '3', '7', '8', '9']),
        ('sample seven', ['7']),
        ('samples 1 and sample 3', ['1', '3']),
        ('sample 13', ['13']),
        ('sample no. 3', ['3']),
        ('samples: 1 to 3', ['1', '2', '3']),
        ('samples 1 , 3', ['1', '3']),
        ('sample1 and sample2', ['1', '2']),
        ('sample 1 20 min', ['1']),  # the value, not sample 20
        # the value after 'to' is not a range end
        ('samples 1 and 2 to 3000', ['1', '2']),
        ('samples 1, 2 and 7 to 4000', ['1', '2', '7']),
        ('sample 1 of subbatch 0', ['1']),
        ('samples with variation 15min', []),  # a condition, not sample numbers
        ('the 20min samples', []),
        ('set 4000 for all samples', []),
        ('sample 6', []),  # there is none: see `unknown`
        ('speed 4000', []),
    ],
)
def test_said_samples(catalog, said, labels):
    assert [s.label for s in said_samples(said, catalog).samples] == labels


def test_prefixed_labels(prefixed):
    assert prefixed.names((3, 4, 5, 7, 8)) == 's_1–s_3, s_5, s_7'
    assert sample_by_label(prefixed, 's_7', None).row == 8  # noqa: PLR2004
    cases = {
        'speed 4000 for s_1, s_2 and s_7': ['s_1', 's_2', 's_7'],
        'samples s_1 to s_3': ['s_1', 's_2', 's_3'],
        'samples 1 to 3': ['s_1', 's_2', 's_3'],  # the number names the sample
        'samples 1 and 2 to 3000': ['s_1', 's_2'],
        'sample seven': ['s_7'],
    }
    for said, labels in cases.items():
        assert [s.label for s in said_samples(said, prefixed).samples] == labels, said
    assert said_samples('sample s_6', prefixed).unknown == ('s_6',)
    result = ground(
        edit(rows=between('s_1', 's_3'), said='speed 4000 for samples 1 to 3'), prefixed
    )
    assert result.rows == (3, 4, 5)


def test_word_labels(words):
    assert words.names((3, 4, 5, 8)) == 'A, B, C, ref'
    cases = {
        'speed 4000 for samples A, B and ref': ['A', 'B', 'ref'],
        'samples A to C': ['A', 'B', 'C'],  # sheet order
        'sample hot and sample cold': ['hot', 'cold'],
        'sample Ctrl-2': ['Ctrl-2'],  # not also Ctrl
        'samples a and b': ['A', 'B'],  # any spelling when only one label fits
        'the reference sample': [],  # not a label: nothing found, nothing guessed
        'sample X': ['x'],
        'speed 4000 for a sample': [],  # 'a' is an article, not sample A
        'A and B': [],  # one-letter labels only count after 'sample(s)'
        'ref and hot': ['ref', 'hot'],
    }
    for said, labels in cases.items():
        assert [s.label for s in said_samples(said, words).samples] == labels, said
    result = ground(
        edit(rows=between('A', 'C'), said='speed 4000 for samples A to C'), words
    )
    assert result.rows == (3, 4, 5)


@pytest.mark.parametrize(
    ('said', 'unknown'),
    [
        ('samples 5, 6 and 7', ('6',)),
        ('sample 6', ('6',)),
        ('samples 1 and 2 to 3000', ()),  # the value is not a sample
        ('samples 1 to 3 4000 rpm', ()),
        ('samples 1 to 3 to 4000', ()),
        ('samples 1 to 3', ()),
        ('samples with variation 15min', ()),
    ],
)
def test_said_samples_unknown(catalog, said, unknown):
    assert said_samples(said, catalog).unknown == unknown


# --- O old value ------------------------------------------------------------------


def test_old_must_be_what_the_cell_holds(catalog):
    why = checked(ground(edit(old='2000'), catalog))
    assert why == (
        "Rotation speed [rpm] (2: Spin Coating) holds '3000' on samples 1–5, 7–13, "
        "not '2000'"
    )
    why = checked(ground(edit(old=None), catalog))
    assert why.endswith('not empty')


def test_old_checked_where_it_was_read_is_not_checked_again(catalog):
    # off its own sheet: the stored result, not the cell today
    assert ground(edit(old='2000'), catalog, old_read=()).checks == ()
    stored = ('Rotation speed [rpm] (2: Spin Coating) holds ... not 2000',)
    assert ground(edit(old='3000'), catalog, old_read=stored).checks == stored


def test_the_old_value_said_is_checked_on_every_sheet(catalog):
    # "speed from 2000 to 4000" on a sheet holding 3000: the user's own
    # words, checked live whatever was stored
    said = 'step 2 rotation speed from 2000 to 4000'
    result = ground(
        edit(old='2000', new='4000', said=said, said_old='2000'), catalog, old_read=()
    )
    assert checked(result) == (
        "Rotation speed [rpm] (2: Spin Coating): you said it was '2000'; "
        "it holds '3000' on samples 1–5, 7–13"
    )


def test_old_describes_the_rows_still_to_change(catalog):
    # samples 1-5, 7 already hold 120: `old` is 115, the value on the others
    result = ground(
        edit(target=SUBSTRATE, old='115', new='120', said='substrate temperature 120'),
        catalog,
    )
    assert isinstance(result, Grounded)
    why = checked(
        ground(
            edit(
                target=SUBSTRATE, old='110', new='120', said='substrate temperature 120'
            ),
            catalog,
        )
    )
    assert why.startswith(
        "Substrate temperature [°C] (5: Close Space Sublimation) holds '115'"
    )


@pytest.fixture(scope='module')
def counting(synthetic_xlsx):
    solvent = letter('1: Cleaning UV-Ozone', 'Solvent 2')

    def change(ws):  # Solvent 2 counts up: PbBr2 on sample 1 .. PbBr13 on sample 13
        for r in range(3, 15):
            ws[f'{solvent}{r}'] = f'PbBr{r - 1}'

    return build(edited(synthetic_xlsx, change))


def test_rows_holding_different_values_take_one_edit(catalog):
    # substrate T: 120 on samples 1-5, 7 and 115 on 8-13; one `old` cannot
    # describe both, so an empty or a held `old` passes, without a note
    for old in (None, '115', '120'):
        result = ground(
            edit(
                target=SUBSTRATE, old=old, new='130', said='substrate temperature 130'
            ),
            catalog,
        )
        assert isinstance(result, Grounded), old
        assert result.rows == ALL_ROWS
        assert (confidence(result), result.notes) == ('high', ())
    # a value none of them holds: the model read another line
    why = checked(
        ground(
            edit(
                target=SUBSTRATE, old='99', new='130', said='substrate temperature 130'
            ),
            catalog,
        )
    )
    assert why.endswith("not '99'")


def substrate_values(synthetic_xlsx, values):
    """A catalog whose substrate temperature cycles through `values`, one
    per row block of three."""
    cell = letter('5: Close Space Sublimation', 'Substrate temperature [°C]')

    def change(ws):
        for i, r in enumerate(range(3, 15)):
            ws[f'{cell}{r}'] = values[(i // 3) % len(values)]

    return build(edited(synthetic_xlsx, change))


def test_three_values_are_listed_and_four_counted(synthetic_xlsx):
    # a foreign `old` is a check, and the refusal says what the rows hold
    three = checked(
        ground(
            edit(
                target=SUBSTRATE, old='99', new='130', said='substrate temperature 130'
            ),
            substrate_values(synthetic_xlsx, [100, 105, 110]),
        )
    )
    assert three.endswith(
        "holds '100' on samples 1–3, 11–13 and '105' on samples 4–5, 7 "
        "and '110' on samples 8–10, not '99'"
    )
    four = checked(
        ground(
            edit(
                target=SUBSTRATE, old='99', new='130', said='substrate temperature 130'
            ),
            substrate_values(synthetic_xlsx, [100, 105, 110, 115]),
        )
    )
    assert four.endswith(
        "holds 4 different values on samples 1–5, 7–13, from '100' on sample 1 "
        "to '115' on sample 13, not '99'"
    )


def test_a_clear_over_different_values_passes(catalog):
    result = ground(
        edit(target=SUBSTRATE, old=None, new='', said='clear substrate temperature'),
        catalog,
    )
    assert isinstance(result, Grounded)
    assert (result.value, result.rows, result.notes) == (None, ALL_ROWS, ())


def test_empty_cells_among_the_values_are_called_empty(synthetic_xlsx):
    solvent = letter('1: Cleaning UV-Ozone', 'Solvent 2')
    half_empty = build(
        edited(
            synthetic_xlsx,
            lambda ws: [ws.__setitem__(f'{solvent}{r}', None) for r in range(3, 9)],
        )
    )
    passed = ground(
        edit(target=CLEAN_SOLVENT_2, old=None, new='DMSO', said='solvent 2 DMSO'),
        half_empty,
    )
    assert isinstance(passed, Grounded)
    why = checked(
        ground(
            edit(target=CLEAN_SOLVENT_2, old='XYZ', new='DMSO', said='solvent 2 DMSO'),
            half_empty,
        )
    )
    assert why == (
        "Solvent 2 (1: Cleaning UV-Ozone) holds empty on samples 1–5, 7 and 'IPA' "
        "on samples 8–13, not 'XYZ'"
    )


def test_a_number_stored_as_text_is_the_same_value(synthetic_xlsx):
    speed = letter('2: Spin Coating', 'Rotation speed [rpm]')
    mixed = build(
        edited(
            synthetic_xlsx,
            lambda ws: [ws.__setitem__(f'{speed}{r}', '3000') for r in range(3, 9)],
        )
    )
    # one value to the user: the strict rule, an empty `old` is a check
    why = checked(ground(edit(old=None), mixed))
    assert why.endswith("holds '3000' on samples 1–5, 7–13, not empty")
    # nor does 3000.0 differ: one amount, however the cells spell it
    spelled = build(
        edited(
            synthetic_xlsx,
            lambda ws: [
                ws.__setitem__(f'{speed}{r}', '3000' if r in range(3, 9) else 3000.0)
                for r in range(3, 15)
            ],
        )
    )
    why = checked(ground(edit(old=None), spelled))
    assert why.endswith("holds '3000' on samples 1–5, 7–13, not empty")


def test_counted_values_run_from_the_first_sample_asked_to_the_last(synthetic_xlsx):
    cell = letter('5: Close Space Sublimation', 'Substrate temperature [°C]')
    cycling = build(
        edited(
            synthetic_xlsx,
            lambda ws: [
                ws.__setitem__(f'{cell}{r}', [100, 105, 110, 115][(r - 3) % 4])
                for r in range(3, 15)
            ],
        )
    )
    why = checked(
        ground(
            edit(
                target=SUBSTRATE,
                rows=between('8', '13'),
                old='99',
                new='130',
                said='substrate temperature 130 for samples 8 to 13',
            ),
            cycling,
        )
    )
    # the first and last of the samples asked, not of the column
    assert why.endswith(
        "holds 4 different values on samples 8–13, from '110' on sample 8 "
        "to '115' on sample 13, not '99'"
    )


def test_a_column_that_counts_up_is_set_for_all_samples(counting):
    result = ground(
        edit(
            target=CLEAN_SOLVENT_2,
            old=None,
            new='PbBr2',
            said='solvent 2 PbBr2 for all samples',
        ),
        counting,
    )
    assert isinstance(result, Grounded)
    assert result.unchanged == (3,)  # sample 1 holds PbBr2 already
    assert result.rows == ALL_ROWS[1:]
    assert result.notes == (
        'Solvent 2 (1: Cleaning UV-Ozone): sample 1 already PbBr2, nothing to change',
    )
    # one of the many values is a fine `old` too
    held = ground(
        edit(target=CLEAN_SOLVENT_2, old='PbBr7', new='PbBr2', said='solvent 2 PbBr2'),
        counting,
    )
    assert isinstance(held, Grounded) and held.rows == ALL_ROWS[1:]
    # a value none of them holds: a check, the values counted the same way
    why = checked(
        ground(
            edit(
                target=CLEAN_SOLVENT_2, old='XYZ', new='PbBr2', said='solvent 2 PbBr2'
            ),
            counting,
        )
    )
    assert why == (
        'Solvent 2 (1: Cleaning UV-Ozone) holds 11 different values on samples '
        "2–5, 7–13, from 'PbBr3' on sample 2 to 'PbBr13' on sample 13, not 'XYZ'"
    )


# --- A anchor ---------------------------------------------------------------------


def ipa(target, equals='IPA', said='time of the IPA 300'):
    return edit(
        target,
        anchor=Anchor(column=CLEAN_SOLVENT_2, equals=equals),
        old='600',
        new='300',
        said=said,
    )


def test_an_anchor_reaches_its_own_number(catalog):
    result = ground(ipa(CLEAN_TIME_2), catalog)  # Solvent 2 -> Time 2
    assert result.rows == ALL_ROWS
    assert confidence(result) == 'high'
    why = checked(ground(ipa(CLEAN_TIME_1), catalog))  # Solvent 2 -> Time 1
    assert why == 'Solvent 2 is number 2, Time 1 [s] is number 1'


def test_an_anchor_must_hold_its_value(catalog):
    why = checked(
        ground(ipa(CLEAN_TIME_2, equals='DMSO', said='time of the DMSO 300'), catalog)
    )
    assert why == (
        "Solvent 2 (1: Cleaning UV-Ozone) holds 'IPA' on samples 1–5, 7–13, not 'DMSO'"
    )


def test_an_anchor_stays_in_its_step(catalog):
    why = checked(ground(ipa(SPEED, said='speed of the IPA 300'), catalog))
    assert why.startswith(
        'Solvent 2 (1: Cleaning UV-Ozone) is not in the step of Rotation speed'
    )


def test_an_anchor_value_missing_from_the_words_is_checked(catalog):
    result = ground(ipa(CLEAN_TIME_2, said='second cleaning time 300'), catalog)
    assert checked(result) == "Solvent 2 (1: Cleaning UV-Ozone): you did not say 'IPA'"
    assert result.doubts == ()


def test_an_anchor_the_table_holds_for_the_one_said_is_checked(catalog):
    # the user said DMSO, the column holds IPA: the model put the table's
    # value in, and the edit would be the IPA step's
    result = ground(ipa(CLEAN_TIME_2, said='time of the DMSO 300'), catalog)
    assert checked(result) == "Solvent 2 (1: Cleaning UV-Ozone): you did not say 'IPA'"
    assert confidence(result) == 'low'


def test_an_anchor_in_other_case_or_spacing_is_the_one_said(catalog):
    result = ground(ipa(CLEAN_TIME_2, said='time of the ipa 300'), catalog)
    assert result.checks == ()


# --- V value in the words ---------------------------------------------------------


def test_a_number_not_said_is_checked(catalog):
    why = checked(ground(edit(new='4100', said='speed 4000'), catalog))
    assert why == (
        "Rotation speed [rpm] (2: Spin Coating): '4100' is not in your words; you said 4000"
    )
    why = checked(ground(edit(new='4000', said='speed 4 krpm'), catalog))
    assert why.endswith('you said 4 krpm')  # the LLM converted itself: a check


def test_a_spoken_number_is_a_note(catalog):
    result = ground(edit(said='speed four thousand'), catalog)
    assert result.notes == (
        "Rotation speed [rpm] (2: Spin Coating): '4000': read from 'four thousand'",
    )
    assert confidence(result) == 'medium'


def test_no_number_in_the_words_is_a_doubt(catalog):
    result = ground(edit(said='set the speed to the usual'), catalog)
    assert result.rows == ALL_ROWS
    assert result.doubts == (
        "Rotation speed [rpm] (2: Spin Coating): '4000' not found in your words",
    )
    assert confidence(result) == 'low'


def test_numbers_of_the_column_name_are_not_values(catalog):
    # the 2 of 'spin coating 2' and the 1 of 'solvent 1'
    assert confidence(ground(edit(said='spin coating 2 speed 4000'), catalog)) == 'high'
    assert (
        confidence(ground(edit(said='step 2 set the speed to 4000'), catalog)) == 'high'
    )
    result = ground(
        edit(VOLUME_3, old='50', new='100', said='step 3 solvent 1 volume 100'), catalog
    )
    assert (confidence(result), result.value) == ('high', 100)
    why = checked(
        ground(
            edit(VOLUME_3, old='50', new='1', said='step 3 solvent 1 volume 100'),
            catalog,
        )
    )
    assert why.endswith('you said 100')


def test_a_value_with_a_unit_is_never_an_index(catalog):
    rate = 'C050'  # Rate 2 [angstrom/s], 1
    result = ground(
        edit(
            rate,
            old='1',
            new='2',
            unit='angstrom per second',
            said='rate 2 angstrom per second',
        ),
        catalog,
    )
    assert (confidence(result), result.value) == ('high', 2)


def test_text_matches_across_spaces_and_hyphens(catalog):
    material = 'C017'  # Material name, Me-4PACz
    result = ground(
        edit(material, old='Me-4PACz', new='2PACz', said='material name to 2 PACz'),
        catalog,
    )
    assert confidence(result) == 'high'


def test_text_is_looked_for_as_written(catalog):
    result = ground(
        edit(
            CLEAN_SOLVENT_1, old='Acetone', new='IPA', said='first cleaning solvent ipa'
        ),
        catalog,
    )
    assert (confidence(result), result.value) == ('high', 'IPA')
    result = ground(
        edit(
            CLEAN_SOLVENT_1,
            old='Acetone',
            new='IPA',
            said='first cleaning solvent isopropanol',
        ),
        catalog,
    )
    assert result.doubts == (
        "Solvent 1 (1: Cleaning UV-Ozone): 'IPA' not found in your words",
    )


def test_text_is_not_compared_as_a_number(catalog):
    # '15min' is text: '15 minutes' is not it as written, '15 MIN' is
    cases = (
        ('variation of sample 1 15 minutes', 'low'),
        ('variation of sample 1 15 MIN', 'high'),
    )
    for said, sure in cases:
        result = ground(
            edit(VARIATION, rows=samples('1'), old='10min', new='15min', said=said),
            catalog,
        )
        assert confidence(result) == sure, said


def test_yes_is_a_true_word(synthetic_xlsx):
    flag = letter(INFO, 'Notes')  # turned into a TRUE/FALSE column

    def change(ws):
        for r in range(3, 15):
            ws[f'{flag}{r}'] = False

    catalog = build(edited(synthetic_xlsx, change))
    notes = 'C009'
    result = ground(edit(notes, old='FALSE', new='YES', said='flag yes'), catalog)
    assert (result.value, confidence(result)) == (True, 'high')
    result = ground(edit(notes, old='FALSE', new='YES', said='flag no'), catalog)
    assert confidence(result) == 'low'


def test_the_tables_empty_marker_is_not_a_value(catalog):
    result = ground(
        edit('C019', old='box1', new='(empty)', said='clear the tool name'), catalog
    )
    assert isinstance(result, Refused)
    assert result.reasons == (
        "Tool/GB name (2: Spin Coating): '(empty)' is how the table shows an "
        'empty cell, not a value',
    )


def test_clearing_needs_a_clearing_word(catalog):
    tool = 'C019'  # Tool/GB name, 'box1'
    result = ground(edit(tool, old='box1', new='', said='clear the tool name'), catalog)
    assert (result.value, confidence(result)) == (None, 'high')
    result = ground(edit(tool, old='box1', new='', said='the tool name'), catalog)
    assert confidence(result) == 'low'


# --- T type and U unit ------------------------------------------------------------


def test_a_unit_that_is_not_the_columns_is_converted(catalog):
    result = ground(edit(new='4', unit='krpm', said='speed 4 krpm'), catalog)
    assert result.value == 4000  # noqa: PLR2004
    rotation = {'old': '30', 'said': 'rotation time 15 minutes'}
    result = ground(edit(TIME, new='15', unit='minutes', **rotation), catalog)
    assert (result.rows, result.value) == (ALL_ROWS, 900)
    result = ground(
        edit(TIME, old='30', new='15', unit='seconds', said='rotation time 15 seconds'),
        catalog,
    )
    assert result.value == 15  # noqa: PLR2004  the column's unit: nothing converted
    result = ground(
        edit(TIME, old='30', new='1.5', unit='min', said='rotation time 1.5 min'),
        catalog,
    )
    assert result.value == 90  # noqa: PLR2004  exact, never 89.99


def test_a_unit_of_another_quantity_is_refused(catalog):
    why = refused(
        ground(
            edit(TIME, old='30', new='15', unit='°C', said='rotation time 15 °C'),
            catalog,
        )
    )
    assert why == 'Rotation time [s] (2: Spin Coating) is in s; 15 °C is not'


def test_a_unit_left_in_the_value_is_refused(catalog):
    why = refused(ground(edit(new='4 krpm', said='speed 4 krpm'), catalog))
    assert (
        why.split(' | ')[0]
        == "Rotation speed [rpm] (2: Spin Coating): '4 krpm' is not a plain number"
    )


def test_text_into_a_number_column_is_refused(catalog):
    why = refused(ground(edit(new='fast', said='speed fast'), catalog))
    assert (
        why
        == "Rotation speed [rpm] (2: Spin Coating) holds numbers; 'fast' is not a number"
    )


def test_values_are_written_in_the_columns_type(catalog):
    written = [
        ground(edit(new='4000', unit='rpm', said='speed 4000 rpm'), catalog).value,
        ground(edit(new='3500.5', said='speed 3500.5'), catalog).value,
        ground(
            edit(AREA, old='0.1', new='0.15', said='sample area 0.15'), catalog
        ).value,
    ]
    assert written == [4000, 3500.5, 0.15]
    result = ground(
        edit(
            VARIATION,
            old='10min',
            new='15min',
            rows=samples('1'),
            said='variation of sample 1 15min',
        ),
        catalog,
    )
    assert result.value == '15min'  # text stays text
    result = ground(
        edit(
            VARIATION,
            old='10min',
            new='15',
            rows=samples('1'),
            said='variation of sample 1 to 15',
        ),
        catalog,
    )
    assert result.value == '15'


def test_dates_keep_the_sheets_form(catalog):
    result = ground(
        edit(DATE, old='20250101', new='20250102', said='date 20250102'), catalog
    )
    assert (result.rows, result.value) == (ALL_ROWS, 20250102)
    for said in ('date 20250132', 'date 2025-02-02'):
        why = refused(
            ground(edit(DATE, old='20250101', new=said[5:], said=said), catalog)
        )
        assert why == (
            f"Date (Experiment Info) holds dates written as 20250101; '{said[5:]}' is not one"
        )
    why = checked(
        ground(
            edit(DATE, old='20250101', new='20250202', said='date 20250201'), catalog
        )
    )
    assert (
        why
        == "Date (Experiment Info): '20250202' is not in your words; you said 20250201"
    )
    # a date said in words: code does not read it yet, the user confirms once
    result = ground(
        edit(DATE, old='20250101', new='20250202', said='date 2nd of February 2025'),
        catalog,
    )
    assert confidence(result) == 'low'
    assert result.value == int('20250202')


# --- how sure: a check or doubt, notes, or neither -------------------------------------------------------------------


def test_confidence_levels(catalog):
    high = ground(
        edit(rows=between('1', '3'), said='speed 4000 for samples 1 to 3'), catalog
    )
    medium = ground(
        edit(rows=between('5', '8'), said='speed 4000 for samples 5 to 8'), catalog
    )
    low = ground(
        edit(rows=between('1', '3'), said='speed 4000 for the first three'), catalog
    )
    assert (confidence(high), confidence(medium), confidence(low)) == (
        'high',
        'medium',
        'low',
    )
    assert medium.notes == ('samples 5 to 8: no sample 6, applied to 3 samples',)


# --- N no-op --------------------------------------------------------------------


def test_a_value_already_everywhere_is_a_warning_not_an_error(catalog):
    result = ground(edit(new='3000', said='speed 3000'), catalog)
    assert isinstance(result, Grounded)
    assert (result.status, result.rows, result.unchanged) == ('noop', (), ALL_ROWS)
    assert result.notes == (
        'Rotation speed [rpm] (2: Spin Coating): all 12 samples already 3000, '
        'nothing to change',
    )


def test_rows_already_holding_the_value_are_left_out(catalog):
    result = ground(
        edit(target=SUBSTRATE, old='115', new='120', said='substrate temperature 120'),
        catalog,
    )
    assert result.status == 'ok'
    assert result.rows == (9, 10, 11, 12, 13, 14)  # samples 8-13 hold 115
    assert result.unchanged == (3, 4, 5, 6, 7, 8)
    assert result.notes == (
        'Substrate temperature [°C] (5: Close Space Sublimation): samples 1–5, 7 '
        'already 120, nothing to change',
    )


@pytest.mark.parametrize(
    ('new', 'stored', 'same'),
    [
        ('3000', 3000, True),
        ('3000', 3000.0, True),
        ('3,000', 3000, True),
        ('four thousand', 4000, True),
        ('3000 rpm', 3000, True),  # the unit is check U's business
        ('3001', 3000, False),
        ('3000', '3000', True),  # text cells compare as text
        ('20min', '20min-hot', False),
        ('Ethanol', 'ethanol', False),
        (' Ethanol ', 'Ethanol', True),
        ('', None, True),
        ('x', None, False),
        ('TRUE', True, True),
        ('1', True, False),
        ('2024-03-05', datetime.datetime(2024, 3, 5), True),  # Excel date cell
        ('2024-03-05T00:00:00', datetime.datetime(2024, 3, 5), True),
        ('2024-03-05', datetime.datetime(2024, 3, 5, 14, 30), False),
        ('2024-03-05T14:30:00', datetime.datetime(2024, 3, 5, 14, 30), True),
        ('14:30:00', datetime.time(14, 30), True),
        ('2024-03-06', datetime.date(2024, 3, 5), False),
    ],
)
def test_same_value(new, stored, same):
    assert same_value(new, stored) is same


# --- the real sheet -------------------------------------------------------------


def test_real_kit_sheet(real_kit_xlsx):
    catalog = build(real_kit_xlsx)
    speed, variation = 'C033', 'C007'
    result = ground(
        edit(
            target=speed,
            rows=Where(where=variation, equals='20min'),
            said='speed 4000 where variation is 20min',
        ),
        catalog,
    )
    assert result.rows == (6, 7, 8)  # samples 4-6, not the 20min-115°Ctsub ones
    result = ground(
        edit(
            target=speed,
            rows=between('20', '25'),
            said='speed 4000 for samples 20 to 25',
        ),
        catalog,
    )
    assert result.rows == (22, 23, 24, 25, 26)
    assert result.notes == ('samples 20 to 25: no sample 22, applied to 5 samples',)
    noop = ground(edit(target=speed, new='3000', said='speed 3000'), catalog)
    assert noop.status == 'noop'


def test_a_type_refusal_also_lists_the_checks(catalog):
    # a word in a number column, and an `old` the cells do not hold
    why = refused(ground(edit(old='2000', new='fast', said='speed fast'), catalog))
    assert why.startswith('Rotation speed [rpm] (2: Spin Coating) holds numbers')
    assert "holds '3000'" in why and "not '2000'" in why


def test_a_unit_said_that_the_column_does_not_have_is_a_check(catalog, acceleration):
    # the model left out the unit the user said: U never sees it (#165)
    said = 'spin coating 2 speed 500 rpm/s'
    result = ground(edit(new='500', said=said), acceleration)
    assert checked(result) == (
        'Rotation speed [rpm] (2: Spin Coating): you said 500 rpm/s, '
        'the column is in rpm'
    )
    hours = {'old': '10', 'new': '2', 'said': 'annealing time 2 hours'}
    result = ground(edit(ANNEAL_TIME, **hours), catalog)  # the unit left out
    assert 'you said 2 hours, the column is in min' in checked(result)
    # the column's unit, though the user said hours
    result = ground(edit(ANNEAL_TIME, unit='min', **hours), catalog)
    assert 'you said 2 hours, the column is in min' in checked(result)
    # only the mentions with another unit are quoted
    said = 'annealing time 100 °C for 100 s'
    result = ground(edit(ANNEAL_TIME, old='10', new='100', said=said), catalog)
    assert 'you said 100 °C, 100 s,' in checked(result)


@pytest.mark.parametrize(
    'said',
    [
        'speed 500 rpm',
        'speed 500 RPM',
        'speed 500 revolutions per minute',
        'speed 500',
        # words after a spoken number, not units
        'step 2 rotation speed five hundred uh for all the samples',
        'speed 500 um for all samples',
        'speed 500 are fine',
    ],
)
def test_no_unit_check_for_the_columns_unit_or_words(catalog, said):
    result = ground(edit(new='500', said=said), catalog)
    assert isinstance(result, Grounded) and result.checks == (), said


def test_the_unit_field_is_checked_like_a_unit_said(catalog):
    refused(ground(edit(new='500', unit='rpm/s', said='speed 500 rpm/s'), catalog))
    # another spelling of the column's unit is the column's unit
    result = ground(
        edit(
            new='500',
            unit='revolutions per minute',
            said='speed 500 revolutions per minute',
        ),
        catalog,
    )
    assert isinstance(result, Grounded) and result.value == 500  # noqa: PLR2004
    # a unit pint does not know, into an empty [rpm] column: refused, never
    # written as text
    for new in ('500', 'five hundred'):
        why = refused(
            ground(
                edit(
                    'C069', old=None, new=new, unit='r/min', said=f'7 speed {new} r/min'
                ),
                catalog,
            )
        )
        assert (
            why
            == f'Rotation speed [rpm] (7: Spin Coating) is in rpm; {new} r/min is not'
        )
    # no number in it: kept as said
    result = ground(edit('C069', old=None, new='fast', said='7 speed fast'), catalog)
    assert isinstance(result, Grounded) and result.value == 'fast'


@pytest.mark.parametrize(
    ('said', 'said_old'),
    [
        ('step 2 rotation speed from 2000 to 4000 for all samples', '2000'),
        ('step 2 rotation speed 4000 instead of two thousand', 'two thousand'),
        ('step 2 rotation speed 4000 instead of 2000 rpm', '2000 rpm'),
    ],
)
def test_a_wrong_old_value_said_is_a_check_even_when_old_is_the_tables(
    catalog, said, said_old
):
    # old is the table's, as the prompt asks; said_old is compared
    result = ground(edit(old='3000', new='4000', said=said, said_old=said_old), catalog)
    assert checked(result) == (
        f'Rotation speed [rpm] (2: Spin Coating): you said it was {said_old!r}; '
        "it holds '3000' on samples 1–5, 7–13"
    )


@pytest.mark.parametrize(
    'said_old', ['3000', 'three thousand', '3,000', '3000 rpm', None, '', '  ']
)
def test_no_check_when_the_old_value_said_is_held_or_none_is_said(catalog, said_old):
    said = 'step 2 rotation speed to 4000'
    result = ground(edit(old='3000', new='4000', said=said, said_old=said_old), catalog)
    assert isinstance(result, Grounded) and result.checks == (), said_old


def test_an_old_text_said_compares_in_any_case(catalog):
    target = next(
        c.id
        for c in catalog.columns
        if c.column.section.label == '8: Evaporation'
        and c.column.header == 'Material name'
    )
    said = 'the material of step 8 is Cu instead of ag'
    result = ground(edit(target, old='Ag', new='Cu', said=said, said_old='ag'), catalog)
    assert isinstance(result, Grounded) and result.checks == ()
    said = 'the material of step 8 is Cu instead of Au'
    result = ground(edit(target, old='Ag', new='Cu', said=said, said_old='Au'), catalog)
    assert "you said it was 'Au'; it holds 'Ag'" in checked(result)


def test_a_wrong_old_of_the_model_keeps_its_own_message(catalog):
    said = 'step 2 rotation speed from 2000 to 4000'
    result = ground(edit(old='2000', new='4000', said=said, said_old='2000'), catalog)
    assert checked(result) == (
        "Rotation speed [rpm] (2: Spin Coating) holds '3000' on samples 1–5, 7–13, "
        "not '2000'"
    )


def test_the_old_value_said_is_checked_over_rows_holding_different_values(
    catalog, synthetic_xlsx
):
    def change(ws):  # samples 1-5 at 2500, the others at 3000
        for r in range(3, 8):
            ws[f'{letter("2: Spin Coating", "Rotation speed [rpm]")}{r}'] = 2500

    mixed = build(edited(synthetic_xlsx, change))
    said = 'step 2 rotation speed from 2500 to 4000 for all samples'
    result = ground(edit(old=None, new='4000', said=said, said_old='2500'), mixed)
    assert "you said it was '2500'; it holds '3000' on samples 7–13" in checked(result)


@pytest.mark.parametrize(
    ('target', 'said_old'),
    [
        (SPEED, 'empty'),  # an empty cell, said in words
        (SPEED, 'nothing'),
        (VOLUME_3, '0.05 ml'),  # another unit, converted: the 50 it holds
        (DATE, '1st of January 2025'),  # dates are not compared yet
    ],
)
def test_no_check_for_an_old_value_said_in_a_form_not_compared(
    catalog, target, said_old
):
    result = ground(edit(target, new='60', said='60', said_old=said_old), catalog)
    assert not any('you said it was' in c for c in getattr(result, 'checks', ()))


def test_a_unit_said_with_another_value_is_not_the_values(catalog):
    said = 'rotation time 45 and annealing time 10 min'
    result = ground(edit(TIME, old='30', new='45', unit='min', said=said), catalog)
    assert "you did not say 'min' with the value" in checked(result)
    # a range: the unit after its end is the unit of both
    said = 'rotation time 5 to 6 minutes'
    result = ground(edit(TIME, old='30', new='5', unit='minutes', said=said), catalog)
    assert (result.value, result.checks) == (300, ())


def test_the_columns_unit_filled_in_by_the_model_is_no_check(catalog):
    result = ground(edit(new='4000', unit='rpm', said='speed 4000'), catalog)
    assert isinstance(result, Grounded) and result.checks == ()
    assert result.value == 4000  # noqa: PLR2004


def test_a_conversion_that_does_not_end_is_refused(catalog):
    said = 'annealing time 100 s'
    why = refused(
        ground(edit(ANNEAL_TIME, old='10', new='100', unit='s', said=said), catalog)
    )
    assert 'cannot' not in why and 'written exactly' in why


def test_kelvin_into_a_celsius_column_is_converted(catalog):
    said = 'step 6 annealing temperature 400 K'
    result = ground(edit('C059', old='130', new='400', unit='K', said=said), catalog)
    assert (result.value, result.checks) == (126.85, ())


def test_an_old_value_said_in_another_unit_is_converted(catalog):
    # rotation time [s] holds 30: 0.5 min is that, 1 min is not
    for said_old, wrong in (('0.5 min', False), ('0.5', False), ('1 min', True)):
        result = ground(
            edit(
                TIME,
                old='30',
                new='1',
                unit='min',
                said_old=said_old,
                said=f'rotation time from {said_old} to 1 min',
            ),
            catalog,
        )
        assert bool(result.checks) == wrong, (said_old, result.checks)
        assert result.value == 60  # noqa: PLR2004


def test_the_unit_must_be_with_every_mention_of_the_amount(catalog):
    said = 'rotation time 2 °C and annealing time 2 min'
    result = ground(edit(TIME, old='30', new='2', unit='min', said=said), catalog)
    assert "not sure 'min' is this value's" in checked(result)


def test_a_fraction_a_conversion_makes_is_written_and_shown(catalog):
    # the column's type comes from what it holds now (30): a fraction is a
    # value like 3500.5 typed into it; the preview shows "0.01 min (0.6 s)"
    said = 'rotation time 0.01 min'
    result = ground(edit(TIME, old='30', new='0.01', unit='min', said=said), catalog)
    assert (result.value, result.checks) == (0.6, ())


def test_a_range_of_unique_numbers_runs_over_the_subbatch_border(split):
    result = ground(
        edit(rows=between('4', '9'), said='speed 4000 for samples 4 to 9'), split
    )
    assert result.rows == (6, 7, 8, 9, 10)
    assert result.checks == () and result.doubts == ()


def test_a_subbatch_named_alone_names_its_samples(split):
    result = ground(
        edit(rows=between('8', '13', subbatch='1'), said='speed 4000 for subbatch 1'),
        split,
    )
    assert result.rows == (9, 10, 11, 12, 13, 14)
    assert result.checks == () and result.doubts == ()


@pytest.mark.parametrize(
    ('rows', 'said'),
    [
        (('8', '10'), 'speed 4000 for the first three samples of subbatch 1'),
        (('12', '13'), 'speed 4000 for the last two samples of subbatch 1'),
    ],
)
def test_sample_words_code_cannot_read_stay_a_doubt(split, rows, said):
    result = ground(edit(rows=between(*rows, subbatch='1'), said=said), split)
    assert result.checks == ()
    assert result.doubts == (
        f'samples {rows[0]} to {rows[1]}: not named in your words',
    )


def test_a_subbatch_with_more_words_about_samples_stays_a_doubt(split):
    # "except" leaves a part code may not read: "the first three ... except 9"
    rows = samples('10', '11', '12', '13', subbatch='1')
    for said in (
        'speed 4000 for the first three samples of subbatch 1 except sample 9',
        'speed 4000 for the first three of subbatch 1',
        'speed 4000 for subbatch 1 except sample 9',
    ):
        result = ground(edit(rows=rows, said=said), split)
        assert result.doubts, said


def test_a_range_on_labels_repeated_per_subbatch_does_not_span(two_subbatches):
    # 7 is only in subbatch 0, 6 only in subbatch 1: no range to follow
    said = said_samples('speed 4000 for samples 7 to 6', two_subbatches)
    assert [s.row for s in said.samples] == [8, 14]
