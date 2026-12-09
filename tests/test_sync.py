from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

import pytest

from conftest import Call, FakeResponse, error_body, file_locale
from webtranslateit import sync as sync_module
from webtranslateit.sync import UnsafePathError, safe_target


def md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def server(manifest_pages: list[list[dict]], files: dict[tuple[int, str], bytes], **special):
    """Routes manifest pages by cursor and downloads by (file_id, locale)."""
    lock = threading.Lock()

    def handle(call: Call) -> FakeResponse:
        if call.path.endswith("/file_manifest"):
            index = int(call.query.get("cursor", "0"))
            more = index + 1 < len(manifest_pages)
            return FakeResponse(
                200,
                {
                    "data": manifest_pages[index],
                    "has_more": more,
                    "next_cursor": str(index + 1) if more else None,
                    "generated_at": "2026-01-01T00:00:00Z",
                },
            )
        parts = call.path.split("/")  # /projects/1/files/3/locales/fr/content
        key = (int(parts[4]), parts[6])
        with lock:
            hook = special.get(f"{key[0]}/{key[1]}")
            if hook:
                response = hook(call)
                if response is not None:
                    return response
        body = files[key]
        if call.headers.get("If-None-Match") == f'"{md5(body)}"':
            return FakeResponse(304)
        return FakeResponse(
            200, body, {"Content-Type": "application/octet-stream", "ETag": f'"{md5(body)}"'}
        )

    return handle


def downloads(calls: list[Call]) -> list[Call]:
    return [c for c in calls if c.path.endswith("/content")]


def test_skips_identical_files_and_downloads_changed_ones(make_client, tmp_path):
    fr, de = b"fr: {a: A}\n", b"de: {a: A}\n"
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "fr.yml").write_bytes(fr)
    old_de = b"de: old\n"
    (tmp_path / "config" / "de.yml").write_bytes(old_de)
    manifest = [
        [file_locale("config/fr.yml", md5(fr), locale_code="fr")],
        [
            file_locale("config/de.yml", md5(de), locale_code="de"),
            file_locale("config/ja.yml", None, file_id=4, locale_code="ja"),
        ],
    ]
    h = make_client(server(manifest, {(3, "de"): de, (4, "ja"): b"ja: {}\n"}))
    result = h.client.sync(1, tmp_path)

    assert sorted(result.downloaded) == ["config/de.yml", "config/ja.yml"]
    assert result.unchanged == ["config/fr.yml"] and result.skipped == []
    assert (tmp_path / "config" / "de.yml").read_bytes() == de
    assert (tmp_path / "config" / "ja.yml").read_bytes() == b"ja: {}\n"
    sent = {c.path: c.headers.get("If-None-Match") for c in downloads(h.calls)}
    assert sent == {
        "/projects/1/files/3/locales/de/content": f'"{md5(old_de)}"',
        "/projects/1/files/4/locales/ja/content": None,
    }
    assert sorted(os.listdir(tmp_path / "config")) == ["de.yml", "fr.yml", "ja.yml"]


def test_downloads_when_not_up_to_date_and_handles_304(make_client, tmp_path):
    fr = b"fr: {}\n"
    (tmp_path / "fr.yml").write_bytes(fr)
    manifest = [[file_locale("fr.yml", md5(fr), up_to_date=False)]]
    h = make_client(server(manifest, {(3, "fr"): fr}))
    result = h.client.sync(1, tmp_path)
    assert result.unchanged == ["fr.yml"]
    assert len(downloads(h.calls)) == 1


def test_filters_by_locale(make_client, tmp_path):
    h = make_client(server([[file_locale("fr.yml", None)]], {(3, "fr"): b"x"}))
    h.client.sync(1, tmp_path, locales=["fr"])
    assert h.calls[0].query["locale"] == "fr"


@pytest.mark.parametrize(
    "path", ["../evil.yml", "a/../../evil.yml", "/etc/evil.yml", "C:\\evil.yml", "..\\evil"]
)
def test_refuses_paths_outside_the_directory(make_client, tmp_path, path):
    root = tmp_path / "root"
    root.mkdir()
    h = make_client(server([[file_locale(path, None)]], {(3, "fr"): b"pwned"}))
    result = h.client.sync(1, root)
    assert result.downloaded == []
    assert result.skipped[0][0] == path and result.skipped[0][1].startswith("refused")
    assert downloads(h.calls) == []
    assert not (tmp_path / "evil.yml").exists()


def test_refuses_symlink_escapes(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(UnsafePathError, match="symlink"):
        safe_target(root, "link/fr.yml")
    assert safe_target(root, "./a//b/fr.yml") == root / "a" / "b" / "fr.yml"


def test_retries_file_not_ready_after_retry_after(make_client, tmp_path):
    attempts = []

    def not_ready_once(call):
        attempts.append(call)
        if len(attempts) == 1:
            return FakeResponse(409, error_body("file_not_ready"), {"Retry-After": "7"})
        return None

    h = make_client(
        server([[file_locale("fr.yml", None)]], {(3, "fr"): b"fr"}, **{"3/fr": not_ready_once})
    )
    result = h.client.sync(1, tmp_path)
    assert result.downloaded == ["fr.yml"] and h.sleeps == [7.0]


def test_reports_api_errors_per_file(make_client, tmp_path):
    gone = {"3/fr": lambda call: FakeResponse(404, error_body("not_found"))}
    h = make_client(server([[file_locale("fr.yml", None)]], {}, **gone))
    result = h.client.sync(1, tmp_path)
    assert result.skipped[0][0] == "fr.yml" and "not_found" in result.skipped[0][1]


def test_writes_atomically(make_client, tmp_path, monkeypatch):
    (tmp_path / "fr.yml").write_bytes(b"old")
    h = make_client(server([[file_locale("fr.yml", md5(b"new"))]], {(3, "fr"): b"new"}))

    def crash(src, dst):
        assert Path(src).read_bytes() == b"new"  # complete before the rename
        raise OSError("disk full")

    monkeypatch.setattr(sync_module.os, "replace", crash)
    with pytest.raises(OSError, match="disk full"):
        h.client.sync(1, tmp_path)
    assert (tmp_path / "fr.yml").read_bytes() == b"old"
    assert os.listdir(tmp_path) == ["fr.yml"]  # no temporary file left behind
