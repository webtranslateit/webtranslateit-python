"""Downloads the file versions of a project that changed since the local copy."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import tempfile
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING

from webtranslateit._generated.models.file_locale import FileLocale
from webtranslateit.errors import ApiError, ConflictError, NotModifiedError

if TYPE_CHECKING:
    from webtranslateit.client import WebTranslateIt

FILE_NOT_READY_ATTEMPTS = 6


@dataclass
class SyncResult:
    """What `sync` did, by path relative to the directory."""

    downloaded: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (path, why)


class UnsafePathError(ValueError):
    """A manifest path would be written outside the sync directory."""


def safe_target(root: Path, path: str) -> Path:
    """Maps a manifest path into `root`, refusing anything that would land outside it."""
    if not path or "\0" in path:
        raise UnsafePathError("empty or invalid path")
    if PurePosixPath(path).is_absolute() or PureWindowsPath(path).anchor:
        raise UnsafePathError("absolute path")
    parts = [p for p in re.split(r"[\\/]", path) if p not in ("", ".")]
    if ".." in parts or not parts:
        raise UnsafePathError("path leaves the directory")
    target = root.joinpath(*parts)
    if not target.resolve().is_relative_to(root.resolve()):
        raise UnsafePathError("path leaves the directory through a symlink")
    return target


def md5_of(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_atomic(target: Path, data: bytes) -> None:
    """Writes through a temporary file in the same folder, then renames it over the target."""
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = target.stat().st_mode & 0o777 if target.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def _sync_entry(client: WebTranslateIt, project_id: int, root: Path, entry: FileLocale) -> str:
    """Returns "downloaded" or "unchanged"; raises UnsafePathError or ApiError."""
    target = safe_target(root, entry.path)
    local = md5_of(target)
    if local and entry.up_to_date and entry.checksum and local == entry.checksum.lower():
        return "unchanged"
    for attempt in range(FILE_NOT_READY_ATTEMPTS):
        try:
            response = client.files.download_file_content_with_http_info(
                project_id,
                entry.file_id,
                entry.locale_code,
                if_none_match=f'"{local}"' if local else None,
            )
            break
        except NotModifiedError:
            return "unchanged"
        except ConflictError as exc:
            if exc.code != "file_not_ready" or attempt == FILE_NOT_READY_ATTEMPTS - 1:
                raise
            client.sleep(exc.retry_after if exc.retry_after is not None else 2.0)
    write_atomic(target, bytes(response.data))
    return "downloaded"


def sync_project(
    client: WebTranslateIt,
    project_id: int,
    directory: Path,
    locales: Iterable[str] | None,
    *,
    concurrency: int = 4,
) -> SyncResult:
    entries: list[FileLocale] = []
    for locale in list(locales) if locales is not None else [None]:
        entries.extend(
            client.paginate(client.files.list_file_manifest, project_id=project_id, locale=locale)
        )

    def run(entry: FileLocale) -> tuple[FileLocale, str]:
        try:
            return entry, _sync_entry(client, project_id, directory, entry)
        except UnsafePathError as exc:
            return entry, f"refused: {exc}"
        except ApiError as exc:
            return entry, f"error: {exc}"

    result = SyncResult()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for entry, outcome in pool.map(run, entries):
            if outcome == "downloaded":
                result.downloaded.append(entry.path)
            elif outcome == "unchanged":
                result.unchanged.append(entry.path)
            else:
                result.skipped.append((entry.path, outcome))
    return result
