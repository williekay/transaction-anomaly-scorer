"""Per-account statistical anomaly scoring for transactions.

Each account gets its own rolling baseline built only from transactions
that were not flagged. A new transaction is scored against that baseline
on four explainable factors: amount (z-score on log amount), hour of day,
merchant category, and recent transaction frequency. The score is the sum
of the factor contributions, and every result carries the factors that
produced it, so a flag can always be explained in plain language.

Two guards matter more than the arithmetic:

- Cold start: with fewer than ``min_history`` baseline transactions the
  scorer reports low confidence and never flags. A new account's first
  large purchase is not evidence of anything yet.
- Contamination: a flagged transaction does not update the baseline.
  Otherwise one fraud burst would teach the baseline that fraud is normal
  and the next identical transaction would sail through.
"""

from __future__ import annotations

import math
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass(frozen=True)
class Transaction:
    account_id: str
    timestamp: datetime
    amount: float
    category: str
    merchant: str = ""
    # Ground-truth label, only set on synthetic evaluation data.
    is_anomaly: bool = False
    anomaly_kind: str | None = None

    def __post_init__(self) -> None:
        if self.amount <= 0:
            raise ValueError(f"amount must be positive, got {self.amount}")
        if not self.account_id or not self.category:
            raise ValueError("account_id and category are required")


@dataclass(frozen=True)
class Factor:
    """One contributing factor to a score, with a human-readable detail."""

    name: str
    contribution: float
    detail: str


@dataclass(frozen=True)
class ScoreResult:
    account_id: str
    score: float
    flagged: bool
    confidence: str  # "low" (cold start), "medium", or "high"
    baseline_size: int
    factors: tuple[Factor, ...] = field(default_factory=tuple)

    def explain(self) -> str:
        parts = "; ".join(
            f"{f.name} +{f.contribution:.2f} ({f.detail})" for f in self.factors
        )
        return f"score {self.score:.2f}: {parts}"


@dataclass(frozen=True)
class ScorerConfig:
    min_history: int = 20       # baseline txns required before flagging
    threshold: float = 2.0      # score at or above this flags
    baseline_window: int = 500  # rolling baseline keeps at most this many
    amount_weight: float = 0.6
    amount_z_cap: float = 8.0
    unseen_category_score: float = 2.6
    rare_category_score: float = 0.8
    unseen_hour_score: float = 2.6
    rare_hour_score: float = 0.8
    unseen_merchant_score: float = 0.6
    unseen_weekday_score: float = 0.5

    def __post_init__(self) -> None:
        if self.min_history < 1 or self.baseline_window < self.min_history:
            raise ValueError("need 1 <= min_history <= baseline_window")
        if self.threshold <= 0:
            raise ValueError("threshold must be positive")


class _Baseline:
    """Rolling window of unflagged transactions for one account."""

    def __init__(self, window: int) -> None:
        self.txns: deque[Transaction] = deque(maxlen=window)

    def __len__(self) -> int:
        return len(self.txns)

    def add(self, txn: Transaction) -> None:
        self.txns.append(txn)

    def amount_stats(self) -> tuple[float, float, float, float]:
        """(mean, std, log-mean, log-std) of baseline amounts."""
        amounts = [t.amount for t in self.txns]
        mean = sum(amounts) / len(amounts)
        var = sum((a - mean) ** 2 for a in amounts) / len(amounts)
        logs = [math.log(a) for a in amounts]
        log_mean = sum(logs) / len(logs)
        log_var = sum((x - log_mean) ** 2 for x in logs) / len(logs)
        # Floor the log-std so a very consistent account does not flag
        # trivial deviations: 0.15 in log space is about a 16% swing.
        return mean, math.sqrt(var), log_mean, max(math.sqrt(log_var), 0.15)

    def category_share(self, category: str) -> float:
        counts = Counter(t.category for t in self.txns)
        return counts.get(category, 0) / len(self.txns)

    def hour_share(self, hour: int) -> float:
        counts = Counter(t.timestamp.hour for t in self.txns)
        return counts.get(hour, 0) / len(self.txns)

    def smoothed_hour_share(self, hour: int) -> float:
        """Share of baseline activity in this hour or its neighbours.

        Active hours are contiguous, so an unseen hour flanked by busy
        hours is almost certainly a sampling gap, not an anomaly. Only
        an hour whose whole neighbourhood is empty is real evidence.
        """
        counts = Counter(t.timestamp.hour for t in self.txns)
        neighbours = sum(counts.get((hour + d) % 24, 0) for d in (-1, 0, 1))
        return neighbours / len(self.txns)

    def merchant_share(self, merchant: str) -> float:
        if not merchant:
            return 1.0
        counts = Counter(t.merchant for t in self.txns if t.merchant)
        return counts.get(merchant, 0) / len(self.txns) if counts else 1.0

    def weekday_share(self, weekday: int) -> float:
        counts = Counter(t.timestamp.weekday() for t in self.txns)
        return counts.get(weekday, 0) / len(self.txns)

    def amount_percentile(self, amount: float) -> float:
        return sum(1 for t in self.txns if t.amount <= amount) / len(self.txns)

    def recent_count(self, when: datetime, span: timedelta) -> int:
        return sum(1 for t in self.txns if when - span <= t.timestamp <= when)

    def typical_daily_rate(self) -> float:
        if len(self.txns) < 2:
            return 0.0
        span_days = max(
            (self.txns[-1].timestamp - self.txns[0].timestamp).total_seconds()
            / 86400.0,
            1.0,
        )
        return len(self.txns) / span_days


class AnomalyScorer:
    """Score transactions against per-account rolling baselines."""

    def __init__(self, config: ScorerConfig | None = None) -> None:
        self.config = config or ScorerConfig()
        self._baselines: dict[str, _Baseline] = {}

    def baseline_size(self, account_id: str) -> int:
        baseline = self._baselines.get(account_id)
        return len(baseline) if baseline else 0

    def baseline_amount_mean(self, account_id: str) -> float | None:
        baseline = self._baselines.get(account_id)
        if not baseline or len(baseline) == 0:
            return None
        return baseline.amount_stats()[0]

    def reset_account(self, account_id: str) -> bool:
        """Forget a baseline (life change, account recovery). Returns
        whether one existed. This is the deliberate escape hatch for the
        contamination guard flagging a permanent behaviour change."""
        return self._baselines.pop(account_id, None) is not None

    def force_feed(self, txn: Transaction) -> int:
        """Fold a transaction into the baseline even if it would flag.
        For analyst-confirmed legitimate behaviour only; returns new size."""
        baseline = self._baselines.setdefault(
            txn.account_id, _Baseline(self.config.baseline_window))
        baseline.add(txn)
        return len(baseline)

    def account_summary(self, account_id: str) -> dict | None:
        baseline = self._baselines.get(account_id)
        if not baseline or len(baseline) == 0:
            return None
        mean, std, _, _ = baseline.amount_stats()
        txns = list(baseline.txns)
        half = max(len(txns) // 2, 1)
        older = sum(t.amount for t in txns[:half]) / half
        newer = sum(t.amount for t in txns[half:]) / max(len(txns) - half, 1)
        return {"account_id": account_id, "baseline_size": len(baseline),
                "amount_mean": round(mean, 2), "amount_std": round(std, 2),
                "categories": sorted({t.category for t in txns}),
                "merchants": sorted({t.merchant for t in txns if t.merchant}),
                "active_hours": sorted({t.timestamp.hour for t in txns}),
                "drift_ratio_newer_vs_older": round(newer / older, 3) if older else None}

    def export_state(self) -> dict:
        return {account: [{"timestamp": t.timestamp.isoformat(),
                           "amount": t.amount, "category": t.category,
                           "merchant": t.merchant} for t in baseline.txns]
                for account, baseline in self._baselines.items()}

    def import_state(self, state: dict) -> int:
        count = 0
        for account, rows in state.items():
            baseline = _Baseline(self.config.baseline_window)
            for row in rows:
                baseline.add(Transaction(
                    account_id=account,
                    timestamp=datetime.fromisoformat(row["timestamp"]),
                    amount=float(row["amount"]), category=row["category"],
                    merchant=row.get("merchant", "")))
                count += 1
            self._baselines[account] = baseline
        return count

    def score(self, txn: Transaction, *, update: bool = True) -> ScoreResult:
        """Score one transaction; by default fold it into the baseline
        afterwards unless it was flagged (contamination guard)."""
        cfg = self.config
        baseline = self._baselines.setdefault(
            txn.account_id, _Baseline(cfg.baseline_window)
        )
        n = len(baseline)

        if n < cfg.min_history:
            result = ScoreResult(
                account_id=txn.account_id,
                score=0.0,
                flagged=False,
                confidence="low",
                baseline_size=n,
                factors=(Factor(
                    "cold_start", 0.0,
                    f"only {n} baseline transactions "
                    f"(need {cfg.min_history}); not flagging on so little history",
                ),),
            )
            if update:
                baseline.add(txn)
            return result

        factors: list[Factor] = []

        # Novelty evidence scales with baseline size: a category unseen
        # in 20 transactions is probably just unsampled, unseen in 200
        # it is real evidence. Without this, early false alarms flag
        # legitimate behaviour and the contamination guard then stops
        # the baseline from ever learning it.
        novelty_scale = n / (n + 15.0)

        # Amount: z-score on log amount, because spending is roughly
        # lognormal and a raw z-score lets a few big purchases inflate
        # the std until nothing looks unusual.
        mean, std, log_mean, log_std = baseline.amount_stats()
        z = (math.log(txn.amount) - log_mean) / log_std
        amount_contrib = cfg.amount_weight * min(max(z, 0.0), cfg.amount_z_cap)
        factors.append(Factor(
            "amount", amount_contrib,
            f"${txn.amount:,.2f} vs baseline mean ${mean:,.2f} "
            f"(std ${std:,.2f}), log-amount z={z:.2f}",
        ))

        # Category: never-seen categories are the strongest single signal
        # after amount; rare ones contribute partially.
        cat_share = baseline.category_share(txn.category)
        if cat_share == 0.0:
            cat_contrib = cfg.unseen_category_score * novelty_scale
            cat_detail = f"category '{txn.category}' never seen for this account"
        elif cat_share < 0.01:
            cat_contrib = cfg.rare_category_score * novelty_scale
            cat_detail = (
                f"category '{txn.category}' is {cat_share:.1%} of baseline"
            )
        else:
            cat_contrib = 0.0
            cat_detail = (
                f"category '{txn.category}' is {cat_share:.1%} of baseline"
            )
        factors.append(Factor("category", cat_contrib, cat_detail))

        # Hour of day: smoothed share (this hour plus neighbours), so a
        # sampling gap inside the active window does not flag.
        hour_share = baseline.hour_share(txn.timestamp.hour)
        smoothed = baseline.smoothed_hour_share(txn.timestamp.hour)
        if smoothed == 0.0:
            hour_contrib = cfg.unseen_hour_score * novelty_scale
            hour_detail = (
                f"hour {txn.timestamp.hour:02d}:00 and its neighbours "
                "never seen for this account"
            )
        elif hour_share == 0.0:
            hour_contrib = cfg.rare_hour_score * novelty_scale
            hour_detail = (
                f"hour {txn.timestamp.hour:02d}:00 unseen, but neighbouring "
                f"hours hold {smoothed:.1%} of baseline activity"
            )
        elif hour_share < 0.01:
            hour_contrib = cfg.rare_hour_score * novelty_scale
            hour_detail = (
                f"hour {txn.timestamp.hour:02d}:00 is {hour_share:.1%} "
                "of baseline activity"
            )
        else:
            hour_contrib = 0.0
            hour_detail = (
                f"hour {txn.timestamp.hour:02d}:00 is {hour_share:.1%} "
                "of baseline activity"
            )
        factors.append(Factor("hour", hour_contrib, hour_detail))

        # Frequency: transactions in the last hour vs the account's
        # typical hourly rate. Only a clear burst contributes.
        recent = baseline.recent_count(txn.timestamp, timedelta(hours=1)) + 1
        expected_hourly = baseline.typical_daily_rate() / 24.0
        if recent >= 5 and recent > 4 * max(expected_hourly, 0.25):
            freq_contrib = min(2.0, 0.4 * (recent - 4))
            freq_detail = (
                f"{recent} transactions in the last hour vs typical "
                f"{expected_hourly:.2f}/hour"
            )
        else:
            freq_contrib = 0.0
            freq_detail = (
                f"{recent} transaction(s) in the last hour, "
                f"typical {expected_hourly:.2f}/hour"
            )
        factors.append(Factor("frequency", freq_contrib, freq_detail))

        # Merchant novelty is deliberately weak, and only counts inside a
        # known category: an unseen merchant in an unseen category is the
        # same evidence as the category factor, and counting both cascades
        # (the contamination guard then never lets the category in).
        merchant_share = baseline.merchant_share(txn.merchant)
        if txn.merchant and merchant_share == 0.0 and cat_share > 0.0:
            factors.append(Factor(
                "merchant", cfg.unseen_merchant_score * novelty_scale,
                f"merchant '{txn.merchant}' never seen for this account"))
        else:
            factors.append(Factor(
                "merchant", 0.0,
                f"merchant '{txn.merchant or 'unspecified'}' is "
                f"{merchant_share:.1%} of baseline"))

        weekday_share = baseline.weekday_share(txn.timestamp.weekday())
        if weekday_share == 0.0:
            factors.append(Factor(
                "weekday", cfg.unseen_weekday_score * novelty_scale,
                f"no baseline activity on weekday {txn.timestamp.weekday()} "
                "(0=Monday)"))
        else:
            factors.append(Factor(
                "weekday", 0.0,
                f"weekday {txn.timestamp.weekday()} is {weekday_share:.1%} "
                "of baseline activity"))

        factors.sort(key=lambda f: f.contribution, reverse=True)
        total = sum(f.contribution for f in factors)
        flagged = total >= cfg.threshold
        result = ScoreResult(
            account_id=txn.account_id,
            score=total,
            flagged=flagged,
            confidence="high" if n >= 50 else "medium",
            baseline_size=n,
            factors=tuple(factors),
        )
        if update and not flagged:
            baseline.add(txn)
        return result
