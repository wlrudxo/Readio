import io
import urllib.error

import pytest

from app.services import metadata_provider_service as metadata


@pytest.mark.parametrize("status", [404, 429, 503])
def test_http_error_closes_body_and_preserves_status_and_headers(monkeypatch, status):
    body = io.BytesIO(b"provider error")
    failure = urllib.error.HTTPError("https://catalog.invalid/", status, "error",
                                     {"Retry-After": "7"}, body)

    def fail(request, **kwargs):
        raise failure

    monkeypatch.setattr(metadata.urllib.request, "urlopen", fail)
    with pytest.raises(urllib.error.HTTPError) as caught:
        metadata._http_get("https://catalog.invalid/")
    assert body.closed
    assert caught.value is failure
    assert caught.value.code == status
    assert caught.value.headers["Retry-After"] == "7"


def test_successful_http_response_closes_body(monkeypatch):
    body = io.BytesIO("試験".encode("utf-8"))
    monkeypatch.setattr(metadata.urllib.request, "urlopen", lambda *args, **kwargs: body)
    assert metadata._http_get("https://catalog.invalid/") == "試験"
    assert body.closed
