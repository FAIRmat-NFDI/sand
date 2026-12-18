"""POST /input-collections/from-sheet against a fake NOMAD."""

from http import HTTPStatus

import pytest
from nomad_fakes import COLLECTION, FakeServices, api
from synthetic_sheet import edited

from sand.services.input_collections import InputCollectionSummary
from sand.services.nomad_api import XLSX_CONTENT_TYPE
from sand.sheet_edit.session import ORIGINAL_FILE

pytestmark = pytest.mark.asyncio

UPLOAD = 'upload-1'


@pytest.fixture
def services() -> FakeServices:
    return FakeServices()


async def post_sheet(services, xlsx: bytes, filename='batch.xlsx', token='tok', **form):
    async with api(services, token) as client:
        return await client.post(
            '/api/input-collections/from-sheet',
            files={'file': (filename, xlsx, XLSX_CONTENT_TYPE)},
            data=form,
        )


async def test_good_sheet_becomes_a_collection(services, synthetic_xlsx):
    response = await post_sheet(services, synthetic_xlsx, name=' batch 7 ')

    assert response.status_code == HTTPStatus.CREATED, response.text
    body = response.json()
    assert body['upload_id'] == UPLOAD
    assert body['entry_id'] == COLLECTION
    assert body['entry_url'] == f'http://nomad/{UPLOAD}/{COLLECTION}'
    assert body['name'] == 'batch 7'
    assert body['created'] is not None  # the list's "uploaded 2 Nov"
    assert services.created == ['batch 7']
    # the file's name: the original's download name
    assert services.descriptions == ['batch.xlsx']
    # the bytes are stored as they came: the job verifies against them
    assert services.writer.files == {ORIGINAL_FILE: synthetic_xlsx}
    assert services.writer.types == {ORIGINAL_FILE: XLSX_CONTENT_TYPE}


async def test_the_list_says_when_each_sheet_was_uploaded(services):
    services.collections = [
        InputCollectionSummary(UPLOAD, 'e-1', 'Batch 7', '2026-11-02T09:30:00+00:00'),
        InputCollectionSummary('upload-0', 'e-0', 'older', None),  # made before
    ]

    async with api(services) as client:
        response = await client.get('/api/input-collections')

    assert response.status_code == HTTPStatus.OK, response.text
    assert [
        (c['name'], c['created']) for c in response.json()['input_collections']
    ] == [
        ('Batch 7', '2026-11-02T09:30:00+00:00'),
        ('older', None),
    ]


async def test_real_kit_sheet_is_accepted(services, real_kit_xlsx):
    # a round trip through openpyxl would lose its formula results; the
    # writer never saves that way, so only the ingest checks decide
    response = await post_sheet(services, real_kit_xlsx)

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert services.writer.files == {ORIGINAL_FILE: real_kit_xlsx}


async def test_nomad_failing_after_creation_takes_the_collection_back(
    services, synthetic_xlsx
):
    services.writer.failing = True

    response = await post_sheet(services, synthetic_xlsx)

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert services.created == ['batch']
    assert services.deleted == [UPLOAD]


async def test_a_collection_that_cannot_be_taken_back_is_named(
    services, synthetic_xlsx
):
    services.writer.failing = True
    services.undeletable = True

    response = await post_sheet(services, synthetic_xlsx)

    assert response.status_code == HTTPStatus.BAD_GATEWAY
    assert response.json()['detail'] == (
        f'NOMAD is down; the half-made sheet {UPLOAD} could not be removed either'
    )


async def test_name_defaults_to_the_file_name(services, synthetic_xlsx):
    response = await post_sheet(services, synthetic_xlsx, filename='Batch 7.xlsx')

    assert response.status_code == HTTPStatus.CREATED, response.text
    assert response.json()['name'] == 'Batch 7'
    assert services.created == ['Batch 7']
    assert services.descriptions == ['Batch 7.xlsx']


async def test_sheet_with_problems_is_refused_before_creating(services, synthetic_xlsx):
    def rename_info(ws):
        ws['A1'] = 'Info'

    response = await post_sheet(services, edited(synthetic_xlsx, rename_info))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        'detail': {
            'problems': [
                "cell A1 must be 'Experiment Info' (found 'Info')",
                "'Experiment Info' has no 'Nomad ID' column",
                "'Experiment Info' has no 'Sample' column",
            ]
        }
    }
    assert services.created == []
    assert services.writer.files == {}


async def test_not_a_spreadsheet(services):
    response = await post_sheet(services, b'not a spreadsheet')

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    [problem] = response.json()['detail']['problems']
    assert problem.startswith('not a readable .xlsx file')
    assert services.created == []


async def test_empty_file(services):
    response = await post_sheet(services, b'')

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert services.created == []


async def test_not_logged_in(services, synthetic_xlsx):
    response = await post_sheet(services, synthetic_xlsx, token=None)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert services.created == []
