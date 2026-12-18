"""PATCH /input-collections/{upload}/name against a fake NOMAD."""

from http import HTTPStatus

import pytest
from nomad_fakes import COLLECTION, UPLOAD, FakeServices, api

pytestmark = pytest.mark.asyncio


@pytest.fixture
def services() -> FakeServices:
    return FakeServices()


async def rename(services, name, token='tok', collection=COLLECTION):
    async with api(services, token) as client:
        return await client.patch(
            f'/api/input-collections/{UPLOAD}/name',
            params={'collection_entry_id': collection},
            json={'name': name},
        )


async def test_rename_gives_the_list_entry_under_its_new_name(services):
    response = await rename(services, '  batch   8 ')

    assert response.status_code == HTTPStatus.OK, response.text
    # no `created`, not even null: the page keeps the one the list gave
    assert response.json() == {
        'upload_id': UPLOAD,
        'entry_id': COLLECTION,
        'entry_url': f'http://nomad/{UPLOAD}/{COLLECTION}',
        'name': 'batch 8',
    }
    # one line, single-spaced: the name as the page and NOMAD show it
    assert services.renamed == ['batch 8']


@pytest.mark.parametrize('name', ['', '   ', '\n\t'])
async def test_a_blank_name_is_refused_before_nomad_is_asked(services, name):
    response = await rename(services, name)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json()['detail'] == 'Give the sheet a name'
    assert services.renamed == []


async def test_nomad_down_is_reported(services):
    services.unrenamable = True

    response = await rename(services, 'batch 8')

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert 'NOMAD is down' in response.json()['detail']


async def test_not_logged_in(services):
    response = await rename(services, 'batch 8', token=None)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert services.renamed == []
