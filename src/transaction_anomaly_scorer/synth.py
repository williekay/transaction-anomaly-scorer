"""Seeded SYNTHETIC transaction generator with labelled anomalies.

All data here is synthetic: invented accounts with invented spending
patterns, plus deliberately injected anomalies whose ground-truth labels
are known. That is what makes detection rate and false alarm rate
measurable. It says nothing about performance on real bank data.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .scorer import Transaction

CATEGORY_POOL = [
    "groceries", "dining", "fuel", "pharmacy", "transit",
    "subscriptions", "retail", "utilities", "coffee", "fitness",
]
# Categories no synthetic account uses normally; injected category jumps
# land here so they are genuinely unseen for the account.
JUMP_CATEGORIES = ["crypto_exchange", "wire_transfer", "gift_cards"]

ANOMALY_KINDS = ("amount_outlier", "odd_hour", "category_jump")


@dataclass(frozen=True)
class SyntheticData:
    transactions: tuple[Transaction, ...]  # chronological, labelled
    accounts: int
    days: int


@dataclass
class _Profile:
    account_id: str
    median_amount: float
    log_sigma: float
    active_hours: list[int]
    categories: list[str]
    category_weights: list[float]


def _make_profile(rng: random.Random, index: int) -> _Profile:
    start_hour = rng.randint(6, 10)
    span = rng.randint(10, 13)
    hours = [(start_hour + i) % 24 for i in range(span)]
    categories = rng.sample(CATEGORY_POOL, rng.randint(4, 6))
    weights = [rng.uniform(0.5, 3.0) for _ in categories]
    return _Profile(
        account_id=f"synthetic-acct-{index:02d}",
        median_amount=rng.uniform(30.0, 120.0),
        log_sigma=rng.uniform(0.35, 0.5),
        active_hours=hours,
        categories=categories,
        category_weights=weights,
    )


def _normal_txn(
    rng: random.Random, profile: _Profile, day_start: datetime
) -> Transaction:
    hour = rng.choice(profile.active_hours)
    ts = day_start + timedelta(
        hours=hour, minutes=rng.randint(0, 59), seconds=rng.randint(0, 59)
    )
    amount = rng.lognormvariate(math.log(profile.median_amount), profile.log_sigma)
    category = rng.choices(profile.categories, profile.category_weights)[0]
    return Transaction(
        account_id=profile.account_id,
        timestamp=ts,
        amount=round(max(amount, 1.0), 2),
        category=category,
        merchant=f"synthetic-{category}-merchant",
    )



def _anomaly_txn(
    rng: random.Random, profile: _Profile, day_start: datetime, kind: str
) -> Transaction:
    base = _normal_txn(rng, profile, day_start)
    if kind == "amount_outlier":
        amount = round(profile.median_amount * rng.uniform(8.0, 20.0), 2)
        return Transaction(
            profile.account_id, base.timestamp, amount, base.category,
            base.merchant, is_anomaly=True, anomaly_kind=kind,
        )
    if kind == "odd_hour":
        # 01:00-04:59, outside every profile's active window by construction
        # (active windows start at 06:00 at the earliest and span <=13h,
        # so they end by 23:00 at the latest).
        ts = day_start + timedelta(
            hours=rng.randint(1, 4), minutes=rng.randint(0, 59)
        )
        return Transaction(
            profile.account_id, ts, base.amount, base.category,
            base.merchant, is_anomaly=True, anomaly_kind=kind,
        )
    if kind == "category_jump":
        category = rng.choice(JUMP_CATEGORIES)
        return Transaction(
            profile.account_id, base.timestamp, base.amount, category,
            f"synthetic-{category}-merchant",
            is_anomaly=True, anomaly_kind=kind,
        )
    raise ValueError(f"unknown anomaly kind: {kind}")


def generate(
    seed: int = 42,
    accounts: int = 12,
    days: int = 60,
    anomalies_per_account: int = 6,
    anomaly_start_day: int = 20,
) -> SyntheticData:
    """Generate labelled synthetic transactions, deterministically.

    Anomalies are injected only from ``anomaly_start_day`` onward so each
    account has a real baseline by then; scoring a cold-start account's
    "anomaly" would measure the cold-start guard, not detection.
    """
    rng = random.Random(seed)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    profiles = [_make_profile(rng, i) for i in range(accounts)]
    txns: list[Transaction] = []

    for profile in profiles:
        for day in range(days):
            day_start = start + timedelta(days=day)
            for _ in range(rng.randint(2, 5)):
                txns.append(_normal_txn(rng, profile, day_start))
        for i in range(anomalies_per_account):
            day = rng.randint(anomaly_start_day, days - 1)
            kind = ANOMALY_KINDS[i % len(ANOMALY_KINDS)]
            txns.append(
                _anomaly_txn(rng, profile, start + timedelta(days=day), kind)
            )

    txns.sort(key=lambda t: t.timestamp)
    return SyntheticData(tuple(txns), accounts=accounts, days=days)
