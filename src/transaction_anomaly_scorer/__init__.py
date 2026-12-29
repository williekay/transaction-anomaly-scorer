"""Statistical per-account transaction anomaly scoring with explanations."""

from .scorer import (
    AnomalyScorer, Factor, ScoreResult, ScorerConfig, Transaction,
)
from .synth import SyntheticData, generate

from .config import AppConfig
from .errors import AppError, ConflictError, NotFoundError, ValidationError
from .repository import AnomalyRepository
from .service import AnomalyService

__all__ = [
    "AnomalyRepository", "AnomalyService", "AppConfig", "AppError", "ConflictError", "NotFoundError", "ValidationError",
    "AnomalyScorer", "Factor", "ScoreResult", "ScorerConfig",
    "SyntheticData", "Transaction", "generate",
]
__version__ = "0.2.0"
