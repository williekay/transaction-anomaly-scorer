"""Statistical per-account transaction anomaly scoring with explanations."""

from .scorer import (
    AnomalyScorer, Factor, ScoreResult, ScorerConfig, Transaction,
)
from .synth import SyntheticData, generate

__all__ = [
    "AnomalyScorer", "Factor", "ScoreResult", "ScorerConfig",
    "SyntheticData", "Transaction", "generate",
]
__version__ = "0.1.0"
