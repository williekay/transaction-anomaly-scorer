# API notes

GET /health /metrics /scores?account_id=&flagged=1&limit=&offset= /accounts/{id}/summary. POST /score, /score/batch {transactions}, /accounts/{id}/reset, /accounts/{id}/force-feed, /seed, /evaluate {seed}.

All responses are JSON. List endpoints accept `limit`/`offset` and return `{items, total, limit, offset}`. Errors return `{error, detail}` (400 validation, 404 not_found, 409 conflict). `GET /health` and `GET /metrics` exist on every service. Seed/demo data is synthetic and labelled in the payloads.
