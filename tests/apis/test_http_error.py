"""NOMAD's errors as sand answers them."""

import pytest

from sand.apis.shared.http import http_error
from sand.services.nomad_api import NomadAPIError, NomadAuthError


@pytest.mark.parametrize(
    ('exc', 'status'),
    [
        (NomadAuthError(401, '{"detail": "no token"}', step='s'), 401),
        # not allowed is no logout: the page says the login ended only on a 401
        (NomadAuthError(403, '{"detail": "no write access"}', step='s'), 403),
        (NomadAPIError(404, '{"detail": "gone"}', step='s'), 404),
        (NomadAPIError(500, 'boom', step='s'), 502),
    ],
)
def test_nomad_errors_keep_their_meaning(exc, status):
    assert http_error(exc).status_code == status
