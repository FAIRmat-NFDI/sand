"""The live transcript's key terms: the wake words first, then the open
sheet's words, then the fixed lab list, within Deepgram's budget."""

from urllib.parse import parse_qs, urlparse

from sand.services.deepgram import (
    MAX_KEYTERM_WORDS,
    MAX_SHEET_TERMS,
    WAKE_KEYTERMS,
    deepgram_url,
    keyterms_for,
)


def _keyterms(url: str) -> list[str]:
    return parse_qs(urlparse(url).query).get('keyterm', [])


def test_wake_words_then_the_sheets_words_then_the_fixed_list():
    terms = keyterms_for(['PbI2', 'DMSO'], ['Spin Coating', 'Ethanol'])
    assert terms == [*WAKE_KEYTERMS, 'Spin Coating', 'Ethanol', 'PbI2', 'DMSO']


def test_no_repeats_whatever_the_case_and_no_blanks():
    terms = keyterms_for(['ethanol', 'PbI2'], ['Ethanol', '  ', 'spin  coating'])
    assert terms == [*WAKE_KEYTERMS, 'Ethanol', 'spin coating', 'PbI2']


def test_the_word_budget_cuts_the_fixed_list_last():
    fixed = [f'term{i}' for i in range(MAX_KEYTERM_WORDS)]
    terms = keyterms_for(fixed, ['Ethanol'])
    assert terms[: len(WAKE_KEYTERMS) + 1] == [*WAKE_KEYTERMS, 'Ethanol']
    assert sum(len(t.split()) for t in terms) <= MAX_KEYTERM_WORDS
    kept = len(terms) - len(WAKE_KEYTERMS) - 1
    assert terms[-1] == f'term{kept - 1}'  # the fixed list, cut at the end
    assert f'term{MAX_KEYTERM_WORDS - 1}' not in terms


def test_a_sheet_with_many_words_leaves_room_for_the_fixed_list():
    sheet = [f'column name {i}' for i in range(100)]
    terms = keyterms_for(['PbI2'], sheet)
    assert 'PbI2' in terms
    assert sum(t.startswith('column name') for t in terms) == MAX_SHEET_TERMS


def test_the_url_carries_them_for_nova_3_only():
    nova3 = deepgram_url('nova-3', ['PbI2'], ['Ethanol'])
    assert _keyterms(nova3) == [*WAKE_KEYTERMS, 'Ethanol', 'PbI2']
    assert _keyterms(deepgram_url('nova-2', ['PbI2'], ['Ethanol'])) == []
    # no fixed list configured: the wake words and the sheet's words still
    assert _keyterms(deepgram_url('nova-3', [], ['Ethanol'])) == [
        *WAKE_KEYTERMS,
        'Ethanol',
    ]
