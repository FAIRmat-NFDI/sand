from dataclasses import replace

import pytest

from sand.rules.sending import nomad_ids, not_sendable, some_of
from sand.sheet_edit import catalog


@pytest.fixture(scope='module')
def built(synthetic_xlsx):
    return catalog.build(synthetic_xlsx)


def with_ids(built, *ids):
    """The catalog with its first samples only, of these Nomad IDs."""
    samples = [replace(s, nomad_id=i) for s, i in zip(built.samples, ids, strict=False)]
    return replace(built, samples=tuple(samples))


def test_a_sheet_with_a_batch_and_own_ids_can_go(built):
    sheet = with_ids(built, 'KIT_B_1', 'KIT_B_2')
    assert nomad_ids(sheet) == ['KIT_B_1', 'KIT_B_2']
    assert not_sendable(sheet) is None


def test_a_sheet_without_a_batch_name_stays(built):
    assert 'names no batch' in not_sendable(with_ids(built, None))
    assert 'names no batch' in not_sendable(with_ids(built, 'KIT/B_1'))


def test_an_id_of_two_samples_is_named(built):
    why = not_sendable(with_ids(built, 'KIT_B_1', 'KIT_B_1'))
    assert why.startswith('KIT_B_1 is the Nomad ID of more than one sample')


def test_only_the_first_ids_are_named():
    assert some_of(['a', 'b', 'c']) == 'a, b, c'
    assert some_of(['a', 'b', 'c', 'd', 'e']) == 'a, b, c and 2 more'
