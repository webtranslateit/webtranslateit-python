"""The WebTranslateIt client: the generated operations, configured, plus sync helpers."""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol, TypeVar

from webtranslateit._generated.api.files_api import FilesApi
from webtranslateit._generated.api.imports_api import ImportsApi
from webtranslateit._generated.api.locales_api import LocalesApi
from webtranslateit._generated.api.meta_api import MetaApi
from webtranslateit._generated.api.projects_api import ProjectsApi
from webtranslateit._generated.api.segments_api import SegmentsApi
from webtranslateit._generated.api.tokens_api import TokensApi
from webtranslateit._generated.api.translations_api import TranslationsApi
from webtranslateit._generated.configuration import Configuration
from webtranslateit._generated.models.file_import import FileImport
from webtranslateit._generated.models.import_status import ImportStatus
from webtranslateit._http import RetryingApiClient
from webtranslateit._version import __version__
from webtranslateit.errors import ConflictError, ImportFailedError, ImportTimeoutError
from webtranslateit.sync import SyncResult, sync_project

DEFAULT_BASE_URL = "https://webtranslateit.com/api/v2"
USER_AGENT = f"webtranslateit-python/{__version__}"

T_co = TypeVar("T_co", covariant=True)


class Page(Protocol[T_co]):
    """What every list operation answers: `{data, has_more, next_cursor}`."""

    @property
    def data(self) -> Sequence[T_co]: ...
    @property
    def has_more(self) -> bool: ...
    @property
    def next_cursor(self) -> str | None: ...


class WebTranslateIt:
    """A client for API v2.

    The generated operations are grouped by tag, already configured::

        client = WebTranslateIt("wti_...")
        client.segments.list_segments(project_id=1, limit=50)
    """

    def __init__(
        self,
        token: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float | None = 60.0,
        max_retries: int = 4,
        auto_idempotency_key: bool = True,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not token:
            raise ValueError("An API token (wti_...) is required")
        configuration = Configuration(host=base_url.rstrip("/"), access_token=token, retries=False)
        self.api_client = RetryingApiClient(
            configuration,
            max_retries=max_retries,
            timeout=timeout,
            sleep=sleep,
            auto_idempotency_key=auto_idempotency_key,
        )
        self.api_client.user_agent = USER_AGENT
        self.sleep = sleep
        self.tokens = TokensApi(self.api_client)
        self.projects = ProjectsApi(self.api_client)
        self.locales = LocalesApi(self.api_client)
        self.files = FilesApi(self.api_client)
        self.imports = ImportsApi(self.api_client)
        self.segments = SegmentsApi(self.api_client)
        self.translations = TranslationsApi(self.api_client)
        self.meta = MetaApi(self.api_client)

    def close(self) -> None:
        self.api_client.rest_client.pool_manager.clear()

    def __enter__(self) -> WebTranslateIt:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def paginate(self, operation: Callable[..., Page[T_co]], /, **params: Any) -> Iterator[T_co]:
        """Yields every item of a list operation, following `next_cursor` page after page.

        ``for segment in client.paginate(client.segments.list_segments, project_id=1): ...``
        """
        cursor = params.pop("cursor", None)
        while True:
            page = operation(cursor=cursor, **params)
            yield from page.data
            if not page.has_more or not page.next_cursor:
                return
            cursor = page.next_cursor

    def wait_for_import(
        self, project_id: int, import_id: int, *, timeout: float = 600.0, interval: float = 2.0
    ) -> FileImport:
        """Polls `getImport` until the import is final. Raises `ImportFailedError` if it failed."""
        deadline = time.monotonic() + timeout
        while True:
            file_import = self.imports.get_import(project_id, import_id)
            if file_import.status == ImportStatus.SUCCEEDED:
                return file_import
            if file_import.status == ImportStatus.FAILED:
                raise ImportFailedError(file_import)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ImportTimeoutError(project_id, import_id, timeout)
            self.sleep(min(max(interval, 1.0), remaining))  # the API asks for 1s at least

    def push(
        self,
        project_id: int,
        file_id: int,
        locale_code: str,
        content: str | os.PathLike[str] | bytes,
        *,
        merge: bool | None = None,
        keep_missing: bool | None = None,
        minor_changes: bool | None = None,
        if_match: str | None = None,
        wait: bool = True,
        timeout: float = 600.0,
        interval: float = 2.0,
    ) -> FileImport:
        """Uploads a file in one language, from a path or bytes, and waits for its import.

        Identical content answers at once with an import marked `unchanged`. When another
        import of the file is running, waits for it and uploads once more.
        """
        data = bytes(content) if isinstance(content, bytes) else Path(content).read_bytes()

        def upload() -> Any:
            return self.files.upload_file_content_with_http_info(
                project_id,
                file_id,
                locale_code,
                data,
                merge=merge,
                keep_missing=keep_missing,
                minor_changes=minor_changes,
                if_match=if_match,
            )

        try:
            response = upload()
        except ConflictError as exc:
            running = next((d.import_id for d in exc.details if d.import_id), None)
            if exc.code != "import_in_progress" or running is None:
                raise
            with contextlib.suppress(ImportFailedError):  # ours may succeed where it failed
                self.wait_for_import(project_id, running, timeout=timeout, interval=interval)
            response = upload()

        file_import: FileImport = response.data
        if response.status_code == 200 or not wait:
            return file_import
        return self.wait_for_import(project_id, file_import.id, timeout=timeout, interval=interval)

    def sync(
        self,
        project_id: int,
        directory: str | os.PathLike[str],
        locales: Iterable[str] | None = None,
        *,
        concurrency: int = 4,
    ) -> SyncResult:
        """Downloads every file version that changed into `directory`, 4 at a time."""
        return sync_project(self, project_id, Path(directory), locales, concurrency=concurrency)
