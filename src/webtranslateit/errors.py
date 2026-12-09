"""Exceptions raised by the SDK. API errors are never the generator's own exception type."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from webtranslateit._generated.models.file_import import FileImport


class WebTranslateItError(Exception):
    """Base class of every exception this SDK raises."""


@dataclass(frozen=True)
class ErrorDetail:
    """One entry of `error.details`: an invalid field or a conflicting record."""

    code: str
    message: str
    field: str | None = None
    import_id: int | None = None


class ApiError(WebTranslateItError):
    """The API answered with an error status. Branch on `code`, not on `message`."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        type: str | None = None,
        request_id: str | None = None,
        details: tuple[ErrorDetail, ...] = (),
        retry_after: float | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        suffix = f" (request {request_id})" if request_id else ""
        super().__init__(f"{status} {code}: {message}{suffix}")
        self.status = status
        self.code = code
        self.message = message
        self.type = type
        self.request_id = request_id
        self.details = details
        self.retry_after = retry_after
        self.headers: Mapping[str, str] = headers or {}


class NotModifiedError(ApiError):
    """304: the copy matching `If-None-Match` is current."""


class InvalidRequestError(ApiError):
    """400 or 422."""


class AuthenticationError(ApiError):
    """401."""


class PaymentRequiredError(ApiError):
    """402: the organization is frozen."""


class PermissionDeniedError(ApiError):
    """403."""


class NotFoundError(ApiError):
    """404."""


class ConflictError(ApiError):
    """409 or 412."""


class PayloadTooLargeError(ApiError):
    """413."""


class RateLimitError(ApiError):
    """429, after the retries ran out."""


class ServerError(ApiError):
    """5xx."""


class APIConnectionError(WebTranslateItError):
    """The request never got an answer (DNS, refused connection, timeout, TLS)."""


class ImportFailedError(WebTranslateItError):
    """An import ended with `status: failed`."""

    def __init__(self, file_import: FileImport) -> None:
        messages = "; ".join(f"{e.code}: {e.message}" for e in file_import.errors) or "no details"
        super().__init__(f"Import {file_import.id} failed: {messages}")
        self.file_import = file_import
        self.errors = file_import.errors


class ImportTimeoutError(WebTranslateItError, TimeoutError):
    """An import did not finish in time. It may still finish later."""

    def __init__(self, project_id: int, import_id: int, timeout: float) -> None:
        super().__init__(
            f"Import {import_id} of project {project_id} not finished after {timeout}s"
        )
        self.project_id = project_id
        self.import_id = import_id


_BY_STATUS: dict[int, type[ApiError]] = {
    304: NotModifiedError,
    400: InvalidRequestError,
    401: AuthenticationError,
    402: PaymentRequiredError,
    403: PermissionDeniedError,
    404: NotFoundError,
    409: ConflictError,
    412: ConflictError,
    413: PayloadTooLargeError,
    422: InvalidRequestError,
    429: RateLimitError,
}


def parse_retry_after(value: str | None) -> float | None:
    try:
        return max(0.0, float(value)) if value is not None else None
    except ValueError:
        return None


def error_from_response(status: int, body: bytes | None, headers: Mapping[str, str]) -> ApiError:
    """Builds the typed exception for a non-2xx answer, tolerating bodies that are not JSON."""
    error: Any = {}
    try:
        parsed = json.loads(body or b"null")
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
            error = parsed["error"]
    except ValueError:
        pass
    details = tuple(
        ErrorDetail(
            code=str(d.get("code", "")),
            message=str(d.get("message", "")),
            field=d.get("field"),
            import_id=d.get("import_id"),
        )
        for d in error.get("details") or []
        if isinstance(d, dict)
    )
    cls = _BY_STATUS.get(status) or (ServerError if status >= 500 else ApiError)
    return cls(
        status,
        str(error.get("code") or ("not_modified" if status == 304 else "unknown")),
        str(error.get("message") or f"HTTP {status}"),
        type=error.get("type"),
        request_id=error.get("request_id") or headers.get("X-Request-Id"),
        details=details,
        retry_after=parse_retry_after(headers.get("Retry-After")),
        headers=headers,
    )
