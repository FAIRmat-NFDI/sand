"""The fields a new draft starts with: Date, Project_Name, Batch, Subbatch."""

import datetime

import pytest
from synthetic_sheet import SAMPLE_LABELS, edited, letter, with_formula_results

from sand.sheet_edit import catalog
from sand.sheet_edit.start import StartField, start_fields, with_start_fields

INFO = 'Experiment Info'
NOMAD_ID = letter(INFO, 'Nomad ID')


@pytest.fixture
def sheet(synthetic_xlsx) -> bytes:
    """Every sample's Nomad ID as Excel stored it."""
    return with_formula_results(
        synthetic_xlsx,
        {
            f'{NOMAD_ID}{3 + i}': f'KIT_Synth_20250101_B1_0_{label}'
            for i, label in enumerate(SAMPLE_LABELS)
        },
    )


def test_the_four_fields_with_their_values(sheet):
    assert start_fields(sheet) == [
        StartField('Date', ['20250101'], ''),
        StartField('Project_Name', ['Synth'], ''),
        StartField('Batch', ['B1'], ''),
        StartField('Subbatch', ['0'], ''),
    ]


def test_a_field_that_varies_is_kept(sheet):
    column = letter(INFO, 'Subbatch')
    two = edited(sheet, lambda ws: ws.__setitem__(f'{column}4', 1))

    (subbatch,) = [f for f in start_fields(two) if f.header == 'Subbatch']

    assert subbatch == StartField('Subbatch', ['0', '1'], 'the samples differ')
    with pytest.raises(ValueError, match='can not be changed'):
        with_start_fields(two, {'Subbatch': '2'})


def test_every_sample_gets_the_new_values_and_new_nomad_ids(sheet):
    xlsx, changed = with_start_fields(
        sheet, {'Date': '20261221', 'Batch': 'B9', 'Project_Name': 'Synth'}
    )

    # an unchanged value is not listed
    assert changed == {'Date': ['20250101', '20261221'], 'Batch': ['B1', 'B9']}
    ids = [s.nomad_id for s in catalog.build(xlsx).samples]
    assert ids == [f'KIT_Synth_20261221_B9_0_{label}' for label in SAMPLE_LABELS]
    # the date stays a number, as the batch's Excel has it
    assert start_fields(xlsx)[0] == StartField('Date', ['20261221'], '')


def test_nothing_changed_is_the_same_excel(sheet):
    assert with_start_fields(sheet, {'Batch': ' B1 '}) == (sheet, {})


@pytest.mark.parametrize(
    ('new', 'why'),
    [
        ({'Batch': '  '}, 'can not be empty'),
        ({'Date': '2026-12-21'}, 'YYYYMMDD'),
        ({'Date': '20261341'}, 'YYYYMMDD'),
        ({'Subbatch': 'a'}, 'not a number'),
        ({'Sample': '1'}, 'can not be changed'),
    ],
)
def test_a_value_the_nomad_ids_cannot_take_is_refused(sheet, new, why):
    with pytest.raises(ValueError, match=why):
        with_start_fields(sheet, new)


def test_without_excel_s_stored_nomad_ids_nothing_can_change(synthetic_xlsx):
    # never saved by Excel: sand can't prove its recalculation
    assert {f.why_kept for f in start_fields(synthetic_xlsx)} == {
        "sand can't recalculate this Excel's Nomad IDs"
    }


@pytest.mark.parametrize(
    ('value', 'why'),
    [
        (None, 'some samples have no value'),
        ('=1+1', 'a formula makes it'),
        (datetime.datetime(2025, 1, 1), 'an Excel date'),
    ],
)
def test_a_field_kept_says_why(sheet, value, why):
    column = letter(INFO, 'Date')
    changed = edited(sheet, lambda ws: ws.__setitem__(f'{column}4', value))

    (date,) = [f for f in start_fields(changed) if f.header == 'Date']

    assert why in date.why_kept


def test_the_same_number_written_otherwise_is_no_change(sheet):
    assert with_start_fields(sheet, {'Subbatch': '0.0'}) == (sheet, {})


def test_nomad_ids_typed_in_keep_every_field(sheet):
    def typed(ws):
        for i, label in enumerate(SAMPLE_LABELS):
            ws[f'{NOMAD_ID}{3 + i}'] = f'KIT_Synth_20250101_B1_0_{label}'

    fields = start_fields(edited(sheet, typed))

    assert {f.why_kept for f in fields} == {
        'the Nomad IDs are typed in, not made from it'
    }


def test_a_field_the_nomad_id_formula_leaves_out_is_kept(sheet):
    # the IDs without the subbatch: changing it would not change them
    project, date, batch, sample = (
        letter(INFO, h) for h in ('Project_Name', 'Date', 'Batch', 'Sample')
    )

    def without_subbatch(ws):
        for i in range(len(SAMPLE_LABELS)):
            r = 3 + i
            ws[f'{NOMAD_ID}{r}'] = (
                f'=CONCATENATE("KIT_",{project}{r},"_",{date}{r},"_",{batch}{r},"_",{sample}{r})'
            )

    fields = {
        f.header: f.why_kept for f in start_fields(edited(sheet, without_subbatch))
    }

    assert fields['Subbatch'] == 'the Nomad IDs are not made from it'
    # the others are, though Excel's results are gone with openpyxl's save
    assert fields['Batch'] != 'the Nomad IDs are not made from it'
