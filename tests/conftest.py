"""A fake urllib3 transport under the real generated client: no network, full stack."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from urllib3 import HTTPHeaderDict

from webtranslateit import WebTranslateIt

BASE = "https://wti.test/api/v2"


class FakeResponse:
    def __init__(self, status: int, body: Any = None, headers: dict[str, str] | None = None):
        self.status = status
        self.reason = ""
        self.headers = HTTPHeaderDict(headers or {})
        if isinstance(body, bytes):
            self.data = body
        elif body is None:
            self.data = b""
        else:
            self.data = json.dumps(body).encode()
            self.headers.setdefault("Content-Type", "application/json")


@dataclass
class Call:
    method: str
    url: str
    headers: HTTPHeaderDict
    body: Any

    @property
    def path(self) -> str:
        return urlsplit(self.url).path.removeprefix("/api/v2")

    @property
    def query(self) -> dict[str, str]:
        return {k: v[0] for k, v in parse_qs(urlsplit(self.url).query).items()}


Handler = Callable[[Call], "FakeResponse | Exception"]


@dataclass
class FakePool:
    handler: Handler
    calls: list[Call] = field(default_factory=list)

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        call = Call(method, url, HTTPHeaderDict(kwargs.get("headers") or {}), kwargs.get("body"))
        self.calls.append(call)
        result = self.handler(call)
        if isinstance(result, Exception):
            raise result
        return result

    def clear(self) -> None:
        pass


def queue(*responses: FakeResponse | Exception) -> Handler:
    pending = list(responses)
    return lambda call: pending.pop(0)


@dataclass
class Harness:
    client: WebTranslateIt
    pool: FakePool
    sleeps: list[float]

    @property
    def calls(self) -> list[Call]:
        return self.pool.calls


@pytest.fixture
def make_client() -> Callable[..., Harness]:
    def build(handler: Handler, **options: Any) -> Harness:
        sleeps: list[float] = []
        client = WebTranslateIt("wti_test_secret", base_url=BASE, sleep=sleeps.append, **options)
        pool = FakePool(handler)
        client.api_client.rest_client.pool_manager = pool
        return Harness(client, pool, sleeps)

    return build


def error_body(code: str, type_: str = "invalid_request_error", **extra: Any) -> dict[str, Any]:
    return {
        "error": {
            "type": type_,
            "code": code,
            "message": f"Message for {code}",
            "request_id": "req_123",
            "details": extra.get("details", []),
        }
    }


def segment(id_: int) -> dict[str, Any]:
    return {
        "id": id_,
        "key": f"key.{id_}",
        "context": None,
        "plural": False,
        "status": "current",
        "file_id": 1,
        "developer_comment": None,
        "labels": [],
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }


def file_import(id_: int = 7, status: str = "queued", **extra: Any) -> dict[str, Any]:
    return {
        "id": id_,
        "file_id": 3,
        "locale_code": "en",
        "path": "config/locales/en.yml",
        "status": status,
        "stage": None,
        "unchanged": False,
        "errors": [],
        "segments_created": None,
        "segments_updated": None,
        "segments_obsoleted": None,
        "translations_saved": None,
        "translations_skipped": None,
        "created_by": {"type": "api_token", "id": 1, "name": "CI"},
        "created_at": "2026-01-01T00:00:00Z",
        "started_at": None,
        "finished_at": None,
        **extra,
    }


def file_locale(path: str, checksum: str | None, up_to_date: bool = True, **extra: Any) -> dict:
    return {
        "file_id": extra.get("file_id", 3),
        "locale_code": extra.get("locale_code", "fr"),
        "path": path,
        "source": False,
        "checksum": checksum,
        "size": 10,
        "up_to_date": up_to_date,
        "import_status": "idle",
        "content_changed_at": None,
    }
