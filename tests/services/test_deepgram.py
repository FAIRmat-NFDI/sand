"""The live transcript's key terms: the wake words first, then the open
sheet's words, then the fixed lab list, within Deepgram's limit."""

from urllib.parse import parse_qs, urlparse

from sand.services.deepgram import (
    MAX_KEYTERMS,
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


def test_the_limit_cuts_the_fixed_list_last():
    many = [f'term{i}' for i in range(MAX_KEYTERMS)]
    terms = keyterms_for(many, ['Ethanol'])
    assert len(terms) == MAX_KEYTERMS
    assert terms[: len(WAKE_KEYTERMS) + 1] == [*WAKE_KEYTERMS, 'Ethanol']


def test_the_url_carries_them_for_nova_3_only():
    nova3 = deepgram_url('nova-3', ['PbI2'], ['Ethanol'])
    assert _keyterms(nova3) == [*WAKE_KEYTERMS, 'Ethanol', 'PbI2']
    assert _keyterms(deepgram_url('nova-2', ['PbI2'], ['Ethanol'])) == []
    # no fixed list configured: the wake words and the sheet's words still
    assert _keyterms(deepgram_url('nova-3', [], ['Ethanol'])) == [
        *WAKE_KEYTERMS,
        'Ethanol',
    ]
