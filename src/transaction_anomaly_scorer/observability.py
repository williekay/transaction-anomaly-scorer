"""Structured (JSON-lines) logging and a tiny in-process metrics counter.

I keep this dependency-free on purpose: one JSON object per log line is
enough for grep/jq locally and for a log shipper in production, and the
counters back the /metrics endpoint without a metrics library.
"""
from __future__ import annotations
import json
import logging
import threading
from collections import Counter
from datetime import datetime, timezone

class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"ts": datetime.now(timezone.utc).isoformat(),
                   "level": record.levelname, "logger": record.name,
                   "message": record.getMessage()}
        extra = getattr(record, "extra_fields", None)
        if extra:
            payload.update(extra)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)

def get_logger(name: str, level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger(name)
    if not any(isinstance(h.formatter, JsonFormatter) for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(level.upper())
    return logger

def log_event(logger: logging.Logger, message: str, **fields) -> None:
    logger.info(message, extra={"extra_fields": fields})

class Metrics:
    """Thread-safe counters; snapshot() is what /metrics returns."""
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: Counter[str] = Counter()
        self._started = datetime.now(timezone.utc)

    def inc(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self._counters[name] += amount

    def snapshot(self) -> dict:
        with self._lock:
            return {"counters": dict(self._counters),
                    "started_at": self._started.isoformat(),
                    "uptime_seconds": round(
                        (datetime.now(timezone.utc) - self._started).total_seconds(), 3)}
