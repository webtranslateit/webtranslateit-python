from __future__ import annotations

import uuid

import pytest
import urllib3

import webtranslateit as wti
from conftest import FakeResponse, error_body, queue, segment
from webtranslateit._generated.exceptions import ApiException
from webtranslateit.models import SegmentCreate, SegmentUpdate

PROJECT = {
    "id": 1,
    "name": "App",
    "organization_id": 2,
    "source_locale_code": "en",
    "api_tokens_enabled": True,
    "file_count": 1,
    "segment_count": 3,
    "created_at": "2026-01-01T00:00:00Z",
    "updated_at": "2026-01-01T00:00:00Z",
}


def test_sends_token_user_agent_and_base_url(make_client):
    h = make_client(queue(FakeResponse(200, PROJECT)))
    project = h.client.projects.get_project(1)
    assert project.name == "App"
    call = h.calls[0]
    assert call.url == "https://wti.test/api/v2/projects/1"
    assert call.headers["Authorization"] == "Bearer wti_test_secret"
    assert call.headers["User-Agent"] == f"webtranslateit-python/{wti.__version__}"


@pytest.mark.parametrize(
    ("status", "cls"),
    [
        (400, wti.InvalidRequestError),
        (422, wti.InvalidRequestError),
        (401, wti.AuthenticationError),
        (402, wti.PaymentRequiredError),
        (403, wti.PermissionDeniedError),
        (404, wti.NotFoundError),
        (409, wti.ConflictError),
        (412, wti.ConflictError),
        (413, wti.PayloadTooLargeError),
        (429, wti.RateLimitError),
        (500, wti.ServerError),
        (503, wti.ServerError),
    ],
)
def test_maps_statuses_to_exceptions(make_client, status, cls):
    h = make_client(queue(FakeResponse(status, error_body("some_code"))), max_retries=0)
    with pytest.raises(cls) as info:
        h.client.projects.get_project(1)
    assert isinstance(info.value, wti.ApiError)
    assert not isinstance(info.value, ApiException)
    assert (info.value.status, info.value.code) == (status, "some_code")


def test_error_fields(make_client):
    body = error_body(
        "import_in_progress",
        "conflict_error",
        details=[{"code": "import_in_progress", "message": "m", "field": None, "import_id": 9}],
    )
    h = make_client(queue(FakeResponse(409, body, {"Retry-After": "5"})))
    with pytest.raises(wti.ConflictError) as info:
        h.client.files.delete_file(1, 3)
    error = info.value
    assert error.message == "Message for import_in_progress"
    assert error.type == "conflict_error"
    assert error.request_id == "req_123"
    assert error.retry_after == 5.0
    assert error.details == (wti.ErrorDetail("import_in_progress", "m", None, 9),)
    assert len(h.calls) == 1  # 409 is never retried


def test_error_without_json_body(make_client):
    h = make_client(queue(FakeResponse(500, b"<html>oops</html>", {"X-Request-Id": "r9"})))
    with pytest.raises(wti.ServerError) as info:
        h.client.projects.get_project(1)
    assert len(h.calls) == 1  # 500 is not one of the retried statuses
    assert info.value.code == "unknown"
    assert info.value.request_id == "r9"


def test_429_waits_for_retry_after(make_client):
    h = make_client(
        queue(
            FakeResponse(429, error_body("rate_limited"), {"Retry-After": "3"}),
            FakeResponse(200, PROJECT),
        )
    )
    assert h.client.projects.get_project(1).id == 1
    assert len(h.calls) == 2
    assert 3 <= h.sleeps[0] <= 4


def test_429_gives_up_after_five_attempts(make_client):
    h = make_client(
        lambda call: FakeResponse(429, error_body("rate_limited"), {"Retry-After": "1"})
    )
    with pytest.raises(wti.RateLimitError):
        h.client.projects.get_project(1)
    assert len(h.calls) == 5


def test_503_on_get_is_retried_with_backoff(make_client):
    h = make_client(
        queue(
            FakeResponse(503, error_body("service_unavailable")),
            FakeResponse(502, b""),
            FakeResponse(200, PROJECT),
        )
    )
    assert h.client.projects.get_project(1).id == 1
    assert len(h.calls) == 3
    assert 0.25 <= h.sleeps[0] <= 0.5 and 0.5 <= h.sleeps[1] <= 1.0


def test_connection_error_on_get_is_retried(make_client):
    h = make_client(queue(urllib3.exceptions.ProtocolError("reset"), FakeResponse(200, PROJECT)))
    assert h.client.projects.get_project(1).id == 1


def test_connection_error_after_retries(make_client):
    h = make_client(lambda call: urllib3.exceptions.ProtocolError("reset"), max_retries=2)
    with pytest.raises(wti.APIConnectionError):
        h.client.projects.get_project(1)
    assert len(h.calls) == 3


def test_post_gets_an_idempotency_key_kept_across_retries(make_client):
    h = make_client(
        queue(
            FakeResponse(503, error_body("service_unavailable")),
            urllib3.exceptions.ProtocolError("reset"),
            FakeResponse(201, segment(5)),
        )
    )
    created = h.client.segments.create_segment(1, SegmentCreate(key="a", source_text="A"))
    assert created.id == 5
    keys = {call.headers["Idempotency-Key"] for call in h.calls}
    assert len(h.calls) == 3 and len(keys) == 1
    uuid.UUID(keys.pop())


def test_each_post_gets_its_own_key(make_client):
    h = make_client(lambda call: FakeResponse(201, segment(5)))
    h.client.segments.create_segment(1, SegmentCreate(key="a"))
    h.client.segments.create_segment(1, SegmentCreate(key="b"))
    assert h.calls[0].headers["Idempotency-Key"] != h.calls[1].headers["Idempotency-Key"]


def test_caller_key_is_kept(make_client):
    h = make_client(queue(FakeResponse(503, b""), FakeResponse(201, segment(5))))
    h.client.segments.create_segment(1, SegmentCreate(key="a"), idempotency_key="mine")
    assert [c.headers["Idempotency-Key"] for c in h.calls] == ["mine", "mine"]


def test_post_without_a_key_is_not_retried(make_client):
    h = make_client(queue(FakeResponse(503, b"")), auto_idempotency_key=False)
    with pytest.raises(wti.ServerError):
        h.client.segments.create_segment(1, SegmentCreate(key="a"), idempotency_key=None)
    assert len(h.calls) == 1
    assert "Idempotency-Key" not in h.calls[0].headers


def test_patch_is_not_retried(make_client):
    h = make_client(queue(FakeResponse(503, b"")))
    with pytest.raises(wti.ServerError):
        h.client.segments.update_segment(1, 5, SegmentUpdate(key="b"))
    assert len(h.calls) == 1


@pytest.mark.parametrize("status", [400, 404, 409, 422])
def test_4xx_is_never_retried(make_client, status):
    h = make_client(lambda call: FakeResponse(status, error_body("x")))
    with pytest.raises(wti.ApiError):
        h.client.projects.get_project(1)
    assert len(h.calls) == 1 and h.sleeps == []


def test_tag_apis_are_configured(make_client):
    locale = {
        "id": 1,
        "code": "fr",
        "name": "French",
        "source": False,
        "direction": "ltr",
        "parent_code": None,
        "plural_forms": ["one", "other"],
    }
    body = {"data": [locale], "has_more": False, "next_cursor": None}
    h = make_client(queue(FakeResponse(200, body)))
    assert [loc.code for loc in h.client.locales.list_locales(1).data] == ["fr"]
    assert h.calls[0].path == "/projects/1/locales"
    assert type(h.client.locales).__name__ == "LocalesApi"
    assert type(h.client.tokens).__name__ == "TokensApi"


def test_renamed_models_are_exported():
    from webtranslateit import models

    assert {"ErrorBody", "ImportIssue", "ImportIssueCode"} <= set(dir(models))
    assert not {"ApiError", "ImportError", "ImportErrorCode"} & set(dir(models))
