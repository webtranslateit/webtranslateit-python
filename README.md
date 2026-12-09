# webtranslateit

The Python SDK for the [WebTranslateIt](https://webtranslateit.com) API v2.

> **Alpha: the API and the SDK may change.** API v2 is in beta. This SDK, version
> `0.1.0a0`, is built from the API contract version `2.0.0-beta.1`
> (`webtranslateit.API_VERSION`). The contract is published at
> <https://webtranslateit.com/api/v2/openapi.json>; the copy this release was generated from
> is [`openapi.yaml`](openapi.yaml).

## Install

```sh
pip install --pre webtranslateit
```

Python 3.10 or later. The only dependencies are `urllib3`, `pydantic`, `python-dateutil` and
`typing-extensions`. The package is typed (`py.typed`).

## Quick start

Create an API token (`wti_...`) in your project or organization settings.

```python
import os
from webtranslateit import WebTranslateIt, ImportFailedError

with WebTranslateIt(os.environ["WTI_TOKEN"]) as wti:
    # Which projects can this token reach?
    for project in wti.paginate(wti.projects.list_projects):
        print(project.id, project.name, project.source_locale_code)

    project_id = 1234
    source = wti.files.list_files(project_id, path="config/locales/en.yml").data[0]

    # Upload the source file and wait for its import.
    try:
        file_import = wti.push(project_id, source.id, "en", "config/locales/en.yml")
        print("unchanged" if file_import.unchanged else f"{file_import.segments_created} new segments")
    except ImportFailedError as exc:
        for error in exc.errors:
            print(error.code, error.line, error.message)
        raise

    # Download the translations that changed.
    result = wti.sync(project_id, ".", locales=["fr", "de"])
    print("downloaded", result.downloaded)
    print("unchanged", result.unchanged)
    print("skipped", result.skipped)
```

Every operation of the contract is available, grouped by tag and already configured:
`wti.tokens`, `wti.projects`, `wti.locales`, `wti.files`, `wti.imports`,
`wti.segments`, `wti.translations`. Method names are the contract's `operationId` in snake
case, for example `wti.segments.list_segments(project_id, limit=50)` or
`wti.translations.set_translation(project_id, segment_id, "fr", TranslationWrite(text="Bonjour"))`.
Models live in `webtranslateit.models`.

### Helpers

- `wti.paginate(operation, **params)` yields every item of any list operation, following
  `next_cursor` for you.
- `wti.wait_for_import(project_id, import_id, timeout=600, interval=2)` polls an import. It
  returns it when it succeeded, raises `ImportFailedError` (with `.file_import` and `.errors`)
  when it failed, and `ImportTimeoutError` when it takes longer than `timeout` seconds.
- `wti.push(project_id, file_id, locale_code, path_or_bytes, merge=, keep_missing=,
  minor_changes=, if_match=, wait=True)` uploads one file in one language. Identical content
  returns at once with `unchanged: True`. If another import of the file is running, it waits for
  that one and uploads again.
- `wti.sync(project_id, directory, locales=None)` reads the whole file manifest and downloads,
  4 at a time, each file whose local MD5 differs from the server's checksum or that the server
  has not regenerated yet. Files are written atomically (temporary file, then rename). Paths
  that would land outside `directory` (absolute, `..`, through a symlink) are refused and
  reported in `skipped`.

## Errors

Every error answer becomes an exception that subclasses `webtranslateit.ApiError`, with
`status`, `code` (branch on this), `message`, `request_id` (quote it to support), `details`
(per field, with `field` and `import_id`) and `retry_after`.

| Status | Exception |
| --- | --- |
| 400, 422 | `InvalidRequestError` |
| 401 | `AuthenticationError` |
| 402 | `PaymentRequiredError` |
| 403 | `PermissionDeniedError` |
| 404 | `NotFoundError` |
| 409, 412 | `ConflictError` |
| 413 | `PayloadTooLargeError` |
| 429 | `RateLimitError` |
| 5xx | `ServerError` |
| 304 | `NotModifiedError` (a download with `if_none_match` that is still current) |

A request that gets no answer at all raises `APIConnectionError`. All of them derive from
`WebTranslateItError`.

```python
from webtranslateit import ConflictError

try:
    wti.segments.create_segment(project_id, SegmentCreate(key="sign_in.title", source_text="Sign in"))
except ConflictError as exc:
    if exc.code != "duplicate_segment":
        raise
```

## Retries and idempotency

- A 429 is retried after its `Retry-After` delay, plus a little jitter.
- A 502, 503, 504 or a connection error is retried with exponential backoff and jitter, but
  only for `GET`, `HEAD`, `PUT`, `DELETE`, and `POST` requests that carry an `Idempotency-Key`.
  `PATCH` is never retried. No other 4xx is ever retried.
- At most 5 attempts in all (`max_retries=4`).
- Every `POST` gets a random `Idempotency-Key`, kept across its retries, so the server never
  applies it twice. Pass your own with `idempotency_key=` to make a retry safe across processes,
  or turn the automatic key off with `WebTranslateIt(token, auto_idempotency_key=False)`.

```python
wti = WebTranslateIt(token, base_url="https://webtranslateit.com/api/v2", timeout=30, max_retries=2)
```

## Development

```sh
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/ruff check . && .venv/bin/mypy && .venv/bin/pytest
```

`src/webtranslateit/_generated` is generated from `openapi.yaml` by OpenAPI Generator and is
never edited by hand. After a contract change, run `scripts/generate` (needs Docker). CI fails
when the generated code and the contract differ.

## License

MIT, see [LICENSE](LICENSE).
