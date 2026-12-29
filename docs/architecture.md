# Architecture

Per-account rolling baselines built only from unflagged transactions; six explainable factors sum to the score. The service persists scores and baseline state (as the bounded transaction list itself, so restore is exact) and exposes reset/force-feed as the deliberate contamination-guard escape hatches.

Layers, outside in: `cli.py` / `api.py` (transport) -> `service.py` (validation, orchestration, metrics, structured logging) -> domain core (pure rules/state machines) and `repository.py` (SQLite). `config.py` loads env/JSON config, `errors.py` defines typed errors mapped to HTTP status codes and CLI exit code 2, `observability.py` provides JSON-lines logging plus counters behind `/metrics`. Python 3.11+ standard library only.
