"""paginate, wait_for_import and push."""

from __future__ import annotations

import pytest

import webtranslateit as wti
from conftest import FakeResponse, error_body, file_import, queue, segment
from webtranslateit import client as client_module


def page(ids: list[int], cursor: str | None) -> FakeResponse:
    return FakeResponse(
        200,
        {"data": [segment(i) for i in ids], "has_more": cursor is not None, "next_cursor": cursor},
    )


def test_paginate_follows_cursors_across_three_pages(make_client):
    h = make_client(queue(page([1, 2], "c2"), page([3, 4], "c3"), page([5], None)))
    segments = list(h.client.paginate(h.client.segments.list_segments, project_id=9, limit=2))
    assert [s.id for s in segments] == [1, 2, 3, 4, 5]
    assert [c.query.get("cursor") for c in h.calls] == [None, "c2", "c3"]
    assert all(c.query["limit"] == "2" and c.path == "/projects/9/segments" for c in h.calls)


def test_paginate_is_lazy(make_client):
    h = make_client(queue(page([1, 2], "c2"), page([3], None)))
    first = next(iter(h.client.paginate(h.client.segments.list_segments, project_id=9)))
    assert first.id == 1 and len(h.calls) == 1


def test_wait_for_import_returns_the_succeeded_import(make_client):
    h = make_client(
        queue(
            FakeResponse(200, file_import(status="queued")),
            FakeResponse(200, file_import(status="processing", stage="parsing")),
            FakeResponse(200, file_import(status="succeeded", segments_created=4)),
        )
    )
    result = h.client.wait_for_import(1, 7, interval=1)
    assert result.segments_created == 4
    assert h.sleeps == [1.0, 1.0]
    assert h.calls[0].path == "/projects/1/imports/7"


def test_wait_for_import_raises_when_it_failed(make_client):
    errors = [{"code": "parse_error", "message": "bad YAML", "line": 3}]
    h = make_client(queue(FakeResponse(200, file_import(status="failed", errors=errors))))
    with pytest.raises(wti.ImportFailedError) as info:
        h.client.wait_for_import(1, 7)
    assert info.value.file_import.id == 7
    assert info.value.errors[0].line == 3
    assert "bad YAML" in str(info.value)


def test_wait_for_import_times_out(make_client, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(client_module.time, "monotonic", lambda: now[0])
    h = make_client(lambda call: FakeResponse(200, file_import(status="processing")))
    h.client.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
    with pytest.raises(wti.ImportTimeoutError) as info:
        h.client.wait_for_import(1, 7, timeout=5, interval=2)
    assert isinstance(info.value, TimeoutError)
    assert len(h.calls) == 4  # at 0, 2, 4 and 5 seconds


def test_push_unchanged_returns_at_once(make_client):
    imp = file_import(status="succeeded", unchanged=True)
    h = make_client(queue(FakeResponse(200, imp)))
    result = h.client.push(1, 3, "en", b"en:\n  hello: Hello\n", merge=True)
    assert result.unchanged is True
    assert len(h.calls) == 1
    call = h.calls[0]
    assert call.method == "PUT" and call.path == "/projects/1/files/3/locales/en/content"
    assert call.headers["Content-Type"] == "application/octet-stream"
    assert call.body == b"en:\n  hello: Hello\n"
    assert call.query == {"merge": "true"}


def test_push_202_waits_for_the_import(make_client, tmp_path):
    source = tmp_path / "en.yml"
    source.write_bytes(b"en: {}\n")
    h = make_client(
        queue(
            FakeResponse(202, file_import(status="queued")),
            FakeResponse(200, file_import(status="succeeded", segments_created=1)),
        )
    )
    result = h.client.push(1, 3, "en", source, if_match='"abc"')
    assert result.segments_created == 1
    assert h.calls[0].body == b"en: {}\n" and h.calls[0].headers["If-Match"] == '"abc"'
    assert h.calls[1].path == "/projects/1/imports/7"


def test_push_without_wait(make_client):
    h = make_client(queue(FakeResponse(202, file_import(status="queued"))))
    assert h.client.push(1, 3, "en", b"x", wait=False).status == "queued"


def test_push_waits_for_a_running_import_then_retries_once(make_client):
    conflict = error_body(
        "import_in_progress",
        "conflict_error",
        details=[{"code": "import_in_progress", "message": "m", "field": None, "import_id": 42}],
    )
    h = make_client(
        queue(
            FakeResponse(409, conflict),
            FakeResponse(200, file_import(42, status="succeeded")),
            FakeResponse(202, file_import(43, status="queued")),
            FakeResponse(200, file_import(43, status="succeeded")),
        )
    )
    result = h.client.push(1, 3, "en", b"x")
    assert result.id == 43
    assert [(c.method, c.path) for c in h.calls] == [
        ("PUT", "/projects/1/files/3/locales/en/content"),
        ("GET", "/projects/1/imports/42"),
        ("PUT", "/projects/1/files/3/locales/en/content"),
        ("GET", "/projects/1/imports/43"),
    ]


def test_push_gives_up_after_a_second_conflict(make_client):
    conflict = error_body(
        "import_in_progress",
        details=[{"code": "import_in_progress", "message": "m", "field": None, "import_id": 42}],
    )
    h = make_client(
        queue(
            FakeResponse(409, conflict),
            FakeResponse(200, file_import(42, status="failed")),
            FakeResponse(409, conflict),
        )
    )
    with pytest.raises(wti.ConflictError):
        h.client.push(1, 3, "en", b"x")
    assert len(h.calls) == 3
