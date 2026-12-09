"""Checked by `mypy --strict`, never run: the public API keeps the generated types."""

from __future__ import annotations

from typing_extensions import assert_type

from webtranslateit import SyncResult, WebTranslateIt, models


def usage(client: WebTranslateIt) -> None:
    for segment in client.paginate(client.segments.list_segments, project_id=1, limit=50):
        assert_type(segment, models.Segment)
    for entry in client.paginate(client.files.list_file_manifest, project_id=1):
        assert_type(entry, models.FileLocale)
    translation = client.translations.set_translation(
        1, 2, "fr", models.TranslationWrite(text="Bonjour")
    )
    assert_type(translation, models.Translation)
    assert_type(client.push(1, 2, "fr", b"x"), models.FileImport)
    assert_type(client.wait_for_import(1, 2), models.FileImport)
    assert_type(client.sync(1, "."), SyncResult)
