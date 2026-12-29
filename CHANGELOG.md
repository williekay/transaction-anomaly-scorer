# Changelog

## 0.2.0

- Merchant novelty (known categories only, after measuring a false-alarm cascade from double-counting) and weekday factors; reset/force-feed/summary-with-drift/export-import; validation. Synthetic unchanged: 100% detection, 0.17% false alarms, 94.7% precision.
- SQLite scores + baseline state surviving restart; batch; HTTP API; CLI; config; typed errors; structured logging.
- Dockerfile, docker-compose, Makefile, .env.example, docs/, CI Python 3.11/3.12. Tests 17 -> 43.

## 0.1.0

- Initial release: domain core, demo, tests, CI.
