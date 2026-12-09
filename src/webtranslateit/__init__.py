"""Python SDK for the WebTranslateIt API v2."""

from webtranslateit import models
from webtranslateit._version import API_VERSION, __version__
from webtranslateit.client import DEFAULT_BASE_URL, USER_AGENT, WebTranslateIt
from webtranslateit.errors import (
    APIConnectionError,
    ApiError,
    AuthenticationError,
    ConflictError,
    ErrorDetail,
    ImportFailedError,
    ImportTimeoutError,
    InvalidRequestError,
    NotFoundError,
    NotModifiedError,
    PayloadTooLargeError,
    PaymentRequiredError,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    WebTranslateItError,
)
from webtranslateit.sync import SyncResult, UnsafePathError

Client = WebTranslateIt

__all__ = [
    "API_VERSION",
    "DEFAULT_BASE_URL",
    "USER_AGENT",
    "APIConnectionError",
    "ApiError",
    "AuthenticationError",
    "Client",
    "ConflictError",
    "ErrorDetail",
    "ImportFailedError",
    "ImportTimeoutError",
    "InvalidRequestError",
    "NotFoundError",
    "NotModifiedError",
    "PayloadTooLargeError",
    "PaymentRequiredError",
    "PermissionDeniedError",
    "RateLimitError",
    "ServerError",
    "SyncResult",
    "UnsafePathError",
    "WebTranslateIt",
    "WebTranslateItError",
    "__version__",
    "models",
]
