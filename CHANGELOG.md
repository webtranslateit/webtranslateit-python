# Changelog

## 0.1.0-alpha.0 (Python `0.1.0a0`)

First alpha, built from the API v2 contract `2.0.0-beta.1`. The API and the SDK may change.

- Every operation of the contract, generated with OpenAPI Generator 7.28.0 and grouped by tag:
  `tokens`, `projects`, `locales`, `files`, `imports`, `segments`, `translations`.
- Typed exceptions for every error answer (`ApiError` and one subclass per status).
- Retries: 429 after `Retry-After`; 502, 503, 504 and connection errors with backoff for
  idempotent requests. Every `POST` gets an `Idempotency-Key`.
- `paginate`, `wait_for_import`, `push` and `sync` helpers.
