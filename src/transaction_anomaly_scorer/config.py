"""Configuration from environment variables or a JSON file.

Precedence: explicit overrides > environment > JSON file > defaults.
No secrets live in defaults; anything sensitive must come from the
environment of the deployment, never from a committed file.
"""
from __future__ import annotations
import json
import os
from dataclasses import dataclass, fields
from pathlib import Path
from .errors import ConfigError

PREFIX = "ANOMALY_"

@dataclass(frozen=True)
class AppConfig:
    host: str = "127.0.0.1"
    port: int = 8082
    db_path: str = "data/app.db"
    log_level: str = "INFO"

    def __post_init__(self) -> None:
        if not 1 <= self.port <= 65535:
            raise ConfigError(f"port must be 1-65535, got {self.port}")
        if self.log_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ConfigError(f"unknown log_level {self.log_level!r}")

    @classmethod
    def load(cls, config_file: str | None = None, **overrides) -> "AppConfig":
        values: dict = {}
        path = config_file or os.environ.get(PREFIX + "CONFIG")
        if path:
            try:
                values.update(json.loads(Path(path).read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError) as exc:
                raise ConfigError(f"cannot read config file {path}: {exc}") from exc
        known = {f.name for f in fields(cls)}
        unknown = set(values) - known
        if unknown:
            raise ConfigError(f"unknown config keys: {sorted(unknown)}")
        for name in known:
            raw = os.environ.get(PREFIX + name.upper())
            if raw is not None:
                values[name] = int(raw) if name == "port" else raw
        values.update({k: v for k, v in overrides.items() if v is not None})
        try:
            return cls(**values)
        except (TypeError, ValueError) as exc:
            raise ConfigError(str(exc)) from exc
