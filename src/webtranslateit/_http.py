"""The generated ApiClient with retries, idempotency keys and typed errors added."""

from __future__ import annotations

import random
import uuid
from collections.abc import Callable
from typing import Any

import urllib3

from webtranslateit._generated.api_client import ApiClient
from webtranslateit._generated.configuration import Configuration
from webtranslateit._generated.exceptions import ApiException
from webtranslateit._generated.rest import RESTResponse
from webtranslateit.errors import APIConnectionError, error_from_response

RETRYABLE_STATUSES = frozenset({502, 503, 504})
IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE"})
MAX_BACKOFF = 8.0


def _has_header(headers: dict[str, Any], name: str) -> bool:
    return any(k.lower() == name.lower() and v is not None for k, v in headers.items())


class RetryingApiClient(ApiClient):
    """Every generated operation goes through `call_api`, so this is where the policy lives."""

    def __init__(
        self,
        configuration: Configuration,
        *,
        max_retries: int,
        timeout: float | None,
        sleep: Callable[[float], None],
        auto_idempotency_key: bool = True,
    ) -> None:
        super().__init__(configuration)
        self.max_retries = max_retries
        self.timeout = timeout
        self.sleep = sleep
        self.auto_idempotency_key = auto_idempotency_key

    def backoff(self, attempt: int) -> float:
        return min(MAX_BACKOFF, 0.5 * 2.0**attempt) * random.uniform(0.5, 1.0)

    def call_api(
        self,
        method: str,
        url: str,
        header_params: dict[str, Any] | None = None,
        body: Any = None,
        post_params: Any = None,
        _request_timeout: Any = None,
    ) -> RESTResponse:
        method = method.upper()
        headers = dict(header_params or {})
        if (
            method == "POST"
            and self.auto_idempotency_key
            and not _has_header(headers, "Idempotency-Key")
        ):
            headers["Idempotency-Key"] = str(uuid.uuid4())
        retryable = method in IDEMPOTENT_METHODS or (
            method == "POST" and _has_header(headers, "Idempotency-Key")
        )
        timeout = self.timeout if _request_timeout is None else _request_timeout

        attempt = 0
        while True:
            try:
                response: RESTResponse = super().call_api(
                    method, url, headers, body, post_params, timeout
                )
            except urllib3.exceptions.HTTPError as exc:
                if retryable and attempt < self.max_retries:
                    self.sleep(self.backoff(attempt))
                    attempt += 1
                    continue
                raise APIConnectionError(f"{type(exc).__name__}: {exc}") from exc
            except ApiException as exc:  # rest.py wraps TLS errors in its own type
                raise APIConnectionError(str(exc.reason)) from exc

            response.read()  # type: ignore[no-untyped-call]  # generated, unannotated
            status = response.status
            if 200 <= status < 300:
                return response
            error = error_from_response(status, response.data, response.headers)
            if attempt < self.max_retries:
                if status == 429:
                    delay = error.retry_after
                    wait = self.backoff(attempt) if delay is None else delay + random.uniform(0, 1)
                    self.sleep(wait)
                    attempt += 1
                    continue
                if status in RETRYABLE_STATUSES and retryable:
                    self.sleep(self.backoff(attempt))
                    attempt += 1
                    continue
            raise error
