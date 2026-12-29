"""Typed errors. The API layer maps these to HTTP status codes; the CLI
maps them to exit code 2 with the message on stderr. Core code raises these
instead of bare strings so callers can distinguish bad input (their fault)
from missing records and conflicts."""
from __future__ import annotations

class AppError(Exception):
    status = 500
    code = "internal_error"

class ValidationError(AppError, ValueError):
    status = 400
    code = "validation_error"

class NotFoundError(AppError, LookupError):
    status = 404
    code = "not_found"

class ConflictError(AppError):
    status = 409
    code = "conflict"

class ConfigError(AppError):
    status = 500
    code = "config_error"
