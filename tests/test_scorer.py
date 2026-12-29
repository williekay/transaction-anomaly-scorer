"""Tests for the transaction anomaly scorer. All data is synthetic."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from transaction_anomaly_scorer import (
    AnomalyScorer, ScorerConfig, Transaction, generate,
)
from transaction_anomaly_scorer.demo import evaluate

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def txn(account="acct-1", day=0, hour=12, amount=50.0, category="groceries",
        minute=0):
    return Transaction(
        account_id=account,
        timestamp=START + timedelta(days=day, hours=hour, minutes=minute),
        amount=amount,
        category=category,
    )


def warmed_scorer(account="acct-1", n=60):
    """Scorer whose account has a stable baseline: ~$50 groceries/dining
    around midday, one transaction per day."""
    scorer = AnomalyScorer()
    for i in range(n):
        scorer.score(txn(
            account=account, day=i, hour=11 + (i % 3),
            amount=45.0 + (i % 5) * 2.5,
            category="groceries" if i % 2 == 0 else "dining",
        ))
    return scorer


class TestColdStart(unittest.TestCase):
    def test_cold_start_never_flags(self):
        scorer = AnomalyScorer()
        result = scorer.score(txn(amount=100_000.0, category="crypto_exchange",
                                  hour=3))
        self.assertFalse(result.flagged)
        self.assertEqual(result.confidence, "low")
        self.assertEqual(result.score, 0.0)

    def test_cold_start_still_builds_baseline(self):
        scorer = AnomalyScorer()
        for i in range(ScorerConfig().min_history):
            scorer.score(txn(day=i))
        self.assertEqual(
            scorer.baseline_size("acct-1"), ScorerConfig().min_history
        )
        result = scorer.score(txn(day=30))
        self.assertNotEqual(result.confidence, "low")

    def test_custom_min_history(self):
        scorer = AnomalyScorer(ScorerConfig(min_history=5))
        for i in range(5):
            scorer.score(txn(day=i, amount=50.0))
        result = scorer.score(txn(day=6, amount=5_000.0))
        self.assertTrue(result.flagged)


class TestDetection(unittest.TestCase):
    def test_amount_outlier_flagged(self):
        scorer = warmed_scorer()
        result = scorer.score(txn(day=50, amount=2_000.0))
        self.assertTrue(result.flagged)
        self.assertEqual(result.factors[0].name, "amount")

    def test_normal_transaction_not_flagged(self):
        scorer = warmed_scorer()
        result = scorer.score(txn(day=50, amount=52.0))
        self.assertFalse(result.flagged)
        self.assertLess(result.score, ScorerConfig().threshold)

    def test_odd_hour_flagged(self):
        scorer = warmed_scorer()
        result = scorer.score(txn(day=50, hour=3, amount=50.0))
        self.assertTrue(result.flagged)
        hour = [f for f in result.factors if f.name == "hour"][0]
        self.assertGreater(hour.contribution, 0)

    def test_unseen_category_flagged(self):
        scorer = warmed_scorer()
        result = scorer.score(txn(day=50, category="wire_transfer"))
        self.assertTrue(result.flagged)
        cat = [f for f in result.factors if f.name == "category"][0]
        self.assertIn("never seen", cat.detail)

    def test_small_amount_not_flagged(self):
        # Only unusually large amounts contribute; a $2 coffee is fine.
        scorer = warmed_scorer()
        result = scorer.score(txn(day=50, amount=2.0))
        self.assertFalse(result.flagged)


class TestContaminationGuard(unittest.TestCase):
    def test_flagged_txn_does_not_update_baseline(self):
        scorer = warmed_scorer()
        size_before = scorer.baseline_size("acct-1")
        mean_before = scorer.baseline_amount_mean("acct-1")
        result = scorer.score(txn(day=50, amount=5_000.0))
        self.assertTrue(result.flagged)
        self.assertEqual(scorer.baseline_size("acct-1"), size_before)
        self.assertEqual(scorer.baseline_amount_mean("acct-1"), mean_before)

    def test_second_identical_fraud_still_flagged(self):
        scorer = warmed_scorer()
        first = scorer.score(txn(day=50, amount=5_000.0))
        second = scorer.score(txn(day=51, amount=5_000.0))
        self.assertTrue(first.flagged)
        self.assertTrue(second.flagged)

    def test_unflagged_txn_updates_baseline(self):
        scorer = warmed_scorer()
        size_before = scorer.baseline_size("acct-1")
        scorer.score(txn(day=50, amount=55.0))
        self.assertEqual(scorer.baseline_size("acct-1"), size_before + 1)


class TestExplainabilityAndIsolation(unittest.TestCase):
    def test_factors_cover_all_signals_sorted(self):
        scorer = warmed_scorer()
        result = scorer.score(txn(day=50, amount=900.0, hour=3,
                                  category="gift_cards"))
        names = [f.name for f in result.factors]
        self.assertEqual(
            set(names), {"amount", "category", "hour", "frequency", "merchant", "weekday"}
        )
        contributions = [f.contribution for f in result.factors]
        self.assertEqual(contributions, sorted(contributions, reverse=True))
        self.assertAlmostEqual(sum(contributions), result.score)
        self.assertIn("amount", result.explain())

    def test_accounts_are_isolated(self):
        scorer = warmed_scorer(account="acct-1")
        # acct-2 has no history: same transaction is cold start, no flag.
        result = scorer.score(txn(account="acct-2", day=50, amount=5_000.0))
        self.assertFalse(result.flagged)
        self.assertEqual(result.confidence, "low")
        self.assertEqual(scorer.baseline_size("acct-1"), 60)

    def test_frequency_burst_contributes(self):
        scorer = warmed_scorer()
        result = None
        for i in range(6):
            result = scorer.score(txn(day=50, hour=12, minute=i * 5,
                                      amount=50.0))
        freq = [f for f in result.factors if f.name == "frequency"][0]
        self.assertGreater(freq.contribution, 0)

    def test_invalid_amount_rejected(self):
        with self.assertRaises(ValueError):
            txn(amount=0.0)
        with self.assertRaises(ValueError):
            txn(amount=-10.0)


class TestSyntheticEvaluation(unittest.TestCase):
    def test_generation_is_deterministic_and_labelled(self):
        a = generate(seed=7)
        b = generate(seed=7)
        self.assertEqual(a.transactions, b.transactions)
        anomalies = [t for t in a.transactions if t.is_anomaly]
        self.assertEqual(len(anomalies), 12 * 6)
        kinds = {t.anomaly_kind for t in anomalies}
        self.assertEqual(
            kinds, {"amount_outlier", "odd_hour", "category_jump"}
        )
        stamps = [t.timestamp for t in a.transactions]
        self.assertEqual(stamps, sorted(stamps))

    def test_measured_detection_and_false_alarm_rates(self):
        m = evaluate(seed=42)
        self.assertGreaterEqual(m["detected"] / m["anomalies"], 0.9)
        self.assertLessEqual(m["false_alarms"] / m["scored_normals"], 0.02)


if __name__ == "__main__":
    unittest.main()
