"""Layered tests: merchant/weekday factors, baseline management,
repository/service, HTTP API integration, config, CLI, evaluation."""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from transaction_anomaly_scorer import AnomalyScorer, AnomalyService, Transaction
from transaction_anomaly_scorer.api import create_server
from transaction_anomaly_scorer.cli import main as cli_main
from transaction_anomaly_scorer.config import AppConfig
from transaction_anomaly_scorer.errors import ConfigError, NotFoundError
from transaction_anomaly_scorer.repository import AnomalyRepository
from transaction_anomaly_scorer.scorer import ScorerConfig

START = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)  # a Monday


def warmed(account="acct-1", count=40):
    scorer = AnomalyScorer()
    for i in range(count):
        scorer.score(Transaction(
            account_id=account,
            timestamp=START + timedelta(days=i % 20, hours=i % 4),
            amount=40.0 + (i % 9), category="groceries",
            merchant="grocery-shop"))
    return scorer


def factor(result, name):
    return next(f for f in result.factors if f.name == name)


class TestNewFactors(unittest.TestCase):
    def test_unseen_merchant_in_known_category_contributes(self):
        scorer = warmed()
        result = scorer.score(Transaction(
            "acct-1", START + timedelta(days=21), 45.0, "groceries",
            merchant="brand-new-shop"), update=False)
        self.assertGreater(factor(result, "merchant").contribution, 0)

    def test_unseen_merchant_in_unseen_category_not_double_counted(self):
        scorer = warmed()
        result = scorer.score(Transaction(
            "acct-1", START + timedelta(days=21), 45.0, "gift_cards",
            merchant="giftcard-shop"), update=False)
        self.assertEqual(factor(result, "merchant").contribution, 0.0)
        self.assertGreater(factor(result, "category").contribution, 0)

    def test_known_merchant_no_contribution(self):
        scorer = warmed()
        result = scorer.score(Transaction(
            "acct-1", START + timedelta(days=21), 45.0, "groceries",
            merchant="grocery-shop"), update=False)
        self.assertEqual(factor(result, "merchant").contribution, 0.0)

    def test_weekday_factor_present(self):
        scorer = warmed()
        result = scorer.score(Transaction(
            "acct-1", START + timedelta(days=21), 45.0, "groceries",
            merchant="grocery-shop"), update=False)
        self.assertIn("weekday", {f.name for f in result.factors})

    def test_factors_still_sum_to_score(self):
        scorer = warmed()
        result = scorer.score(Transaction(
            "acct-1", START + timedelta(days=21, hours=-9), 900.0, "crypto",
            merchant="crypto-shop"), update=False)
        self.assertAlmostEqual(
            sum(f.contribution for f in result.factors), result.score)


class TestBaselineManagement(unittest.TestCase):
    def test_reset_account(self):
        scorer = warmed()
        self.assertTrue(scorer.reset_account("acct-1"))
        self.assertEqual(scorer.baseline_size("acct-1"), 0)
        self.assertFalse(scorer.reset_account("acct-1"))

    def test_force_feed_grows_baseline(self):
        scorer = warmed()
        before = scorer.baseline_size("acct-1")
        size = scorer.force_feed(Transaction(
            "acct-1", START + timedelta(days=30), 5000.0, "travel"))
        self.assertEqual(size, before + 1)

    def test_account_summary(self):
        scorer = warmed()
        summary = scorer.account_summary("acct-1")
        self.assertEqual(summary["baseline_size"], 40)
        self.assertIn("groceries", summary["categories"])
        self.assertIsNotNone(summary["drift_ratio_newer_vs_older"])
        self.assertIsNone(scorer.account_summary("ghost"))

    def test_export_import_round_trip(self):
        scorer = warmed()
        state = scorer.export_state()
        restored = AnomalyScorer()
        count = restored.import_state(state)
        self.assertEqual(count, 40)
        self.assertEqual(restored.baseline_size("acct-1"), 40)
        self.assertAlmostEqual(restored.baseline_amount_mean("acct-1"),
                               scorer.baseline_amount_mean("acct-1"))

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            ScorerConfig(min_history=0)
        with self.assertRaises(ValueError):
            ScorerConfig(threshold=0)

    def test_transaction_validation(self):
        with self.assertRaises(ValueError):
            Transaction("", START, 10.0, "groceries")
        with self.assertRaises(ValueError):
            Transaction("acct-1", START, 10.0, "")


def make_service():
    return AnomalyService(repository=AnomalyRepository(":memory:"))


TXN = {"account_id": "acct-1", "timestamp": "2026-01-05T12:00:00+00:00",
       "amount": 45.0, "category": "groceries", "merchant": "grocery-shop"}


class TestService(unittest.TestCase):
    def setUp(self):
        self.service = make_service()

    def test_score_cold_start_then_summary(self):
        result = self.service.score(TXN)
        self.assertEqual(result["confidence"], "low")
        self.assertFalse(result["flagged"])
        self.assertEqual(self.service.summary("acct-1")["baseline_size"], 1)

    def test_summary_unknown_account(self):
        with self.assertRaises(NotFoundError):
            self.service.summary("ghost")

    def test_batch_partial_errors(self):
        result = self.service.score_batch([TXN, {"account_id": "x"}])
        self.assertEqual(result["scored"], 1)
        self.assertEqual(len(result["errors"]), 1)

    def test_reset_and_force_feed(self):
        self.service.score(TXN)
        fed = self.service.force_feed({**TXN, "amount": 999.0})
        self.assertEqual(fed["baseline_size"], 2)
        self.assertTrue(self.service.reset("acct-1")["reset"])
        with self.assertRaises(NotFoundError):
            self.service.reset("acct-1")

    def test_seed_flags_anomaly(self):
        result = self.service.seed()
        self.assertTrue(result["synthetic"])
        self.assertTrue(result["anomaly_flagged"])

    def test_evaluate_synthetic_measured(self):
        result = self.service.evaluate_synthetic()
        self.assertTrue(result["synthetic"])
        self.assertEqual(result["detected"], result["anomalies"])
        self.assertLess(result["false_alarm_rate"], 0.01)
        self.assertGreater(result["precision"], 0.9)

    def test_list_scores_filters(self):
        self.service.seed()
        flagged = self.service.list_scores(flagged=True)
        self.assertGreaterEqual(flagged["total"], 1)
        self.assertTrue(all(s["flagged"] for s in flagged["items"]))

    def test_baseline_persistence_across_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "anomaly.db")
            first = AnomalyService(repository=AnomalyRepository(db))
            first.seed()
            reopened = AnomalyService(repository=AnomalyRepository(db))
            summary = reopened.summary("synthetic-acct-1")
            self.assertGreaterEqual(summary["baseline_size"], 30)

    def test_health_and_metrics(self):
        self.service.score(TXN)
        self.assertEqual(self.service.health()["status"], "ok")
        self.assertEqual(self.service.metrics_snapshot()["scores"], 1)


class TestConfig(unittest.TestCase):
    def test_env_override(self):
        os.environ["ANOMALY_PORT"] = "9996"
        try:
            self.assertEqual(AppConfig.load().port, 9996)
        finally:
            del os.environ["ANOMALY_PORT"]

    def test_invalid(self):
        with self.assertRaises(ConfigError):
            AppConfig(port=-1)


class TestApiIntegration(unittest.TestCase):
    def setUp(self):
        self.service = make_service()
        self.server = create_server(self.service, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close()

    def call(self, method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, method=method,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_full_flow(self):
        self.assertEqual(self.call("GET", "/health")[1]["status"], "ok")
        self.assertEqual(self.call("POST", "/seed", {})[0], 201)
        _, scores = self.call("GET", "/scores?flagged=1")
        self.assertGreaterEqual(scores["total"], 1)
        _, summary = self.call("GET", "/accounts/synthetic-acct-1/summary")
        self.assertGreaterEqual(summary["baseline_size"], 30)
        _, result = self.call("POST", "/score", TXN)
        self.assertIn("explanation", result)
        _, reset = self.call("POST", "/accounts/acct-1/reset", {})
        self.assertTrue(reset["reset"])

    def test_evaluate_endpoint(self):
        _, result = self.call("POST", "/evaluate", {})
        self.assertTrue(result["synthetic"])
        self.assertEqual(result["detection_rate"], 1.0)

    def test_errors(self):
        self.assertEqual(self.call("GET", "/accounts/ghost/summary")[0], 404)
        self.assertEqual(self.call("POST", "/score", {"x": 1})[0], 400)
        self.assertEqual(self.call("GET", "/nope")[0], 404)


class TestCli(unittest.TestCase):
    def test_seed_evaluate_summary_scores_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "anomaly.db")
            self.assertEqual(cli_main(["--db", db, "seed"]), 0)
            self.assertEqual(cli_main(["--db", db, "summary", "synthetic-acct-1"]), 0)
            self.assertEqual(cli_main(["--db", db, "scores", "--flagged"]), 0)
            self.assertEqual(cli_main(["--db", db, "evaluate"]), 0)
            self.assertEqual(cli_main(["--db", db, "reset", "synthetic-acct-1"]), 0)


if __name__ == "__main__":
    unittest.main()
