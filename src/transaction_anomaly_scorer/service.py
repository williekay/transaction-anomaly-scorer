"""Service layer: validation, persistence of scores and baselines,
account summaries/reset/force-feed, synthetic seed and evaluation."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from .config import AppConfig
from .demo import evaluate as evaluate_synthetic_demo
from .errors import NotFoundError, ValidationError
from .observability import Metrics, get_logger, log_event
from .repository import AnomalyRepository
from .scorer import AnomalyScorer, ScorerConfig, Transaction

class AnomalyService:
    def __init__(self, config: AppConfig | None = None,
                 repository: AnomalyRepository | None = None,
                 scorer_config: ScorerConfig | None = None) -> None:
        self.config = config or AppConfig()
        self.repo = repository or AnomalyRepository(self.config.db_path)
        self.scorer = AnomalyScorer(scorer_config)
        restored = self.repo.load_state()
        if restored:
            self.scorer.import_state(restored)
        self.metrics = Metrics()
        self.log = get_logger("transaction_anomaly_scorer", self.config.log_level)

    @staticmethod
    def _txn_from(data: dict) -> Transaction:
        try:
            timestamp = data.get("timestamp")
            return Transaction(
                account_id=str(data["account_id"]),
                timestamp=(datetime.fromisoformat(timestamp) if timestamp
                           else datetime.now(timezone.utc)),
                amount=float(data["amount"]), category=str(data["category"]),
                merchant=str(data.get("merchant", "")))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError(f"invalid transaction: {exc}") from exc

    def _persist_state(self) -> None:
        self.repo.save_state(self.scorer.export_state())

    def score(self, data: dict) -> dict:
        txn = self._txn_from(data)
        result = self.scorer.score(txn)
        payload = {"account_id": result.account_id, "score": round(result.score, 4),
                   "flagged": result.flagged, "confidence": result.confidence,
                   "baseline_size": result.baseline_size,
                   "factors": [{"name": f.name,
                                "contribution": round(f.contribution, 4),
                                "detail": f.detail} for f in result.factors],
                   "explanation": result.explain()}
        payload["id"] = self.repo.save_score(payload, {
            "timestamp": txn.timestamp.isoformat(), "amount": txn.amount,
            "category": txn.category, "merchant": txn.merchant})
        self._persist_state()
        self.metrics.inc("flagged" if result.flagged else "scored")
        log_event(self.log, "scored", account_id=txn.account_id,
                  score=payload["score"], flagged=result.flagged)
        return payload

    def score_batch(self, items: list[dict]) -> dict:
        if not isinstance(items, list) or not items:
            raise ValidationError("batch needs a non-empty list")
        results, errors = [], []
        for item in items:
            try:
                results.append(self.score(item))
            except Exception as exc:
                errors.append({"account_id": item.get("account_id"), "error": str(exc)})
        return {"scored": len(results), "flagged": sum(r["flagged"] for r in results),
                "errors": errors, "results": results}

    def summary(self, account_id: str) -> dict:
        summary = self.scorer.account_summary(account_id)
        if summary is None:
            raise NotFoundError(f"no baseline for account {account_id!r}")
        return summary

    def reset(self, account_id: str) -> dict:
        existed = self.scorer.reset_account(account_id)
        self.repo.delete_account(account_id)
        if not existed:
            raise NotFoundError(f"no baseline for account {account_id!r}")
        self.metrics.inc("resets")
        return {"account_id": account_id, "reset": True}

    def force_feed(self, data: dict) -> dict:
        """Analyst-confirmed legitimate txn folded into the baseline."""
        txn = self._txn_from(data)
        size = self.scorer.force_feed(txn)
        self._persist_state()
        self.metrics.inc("force_fed")
        return {"account_id": txn.account_id, "baseline_size": size}

    def list_scores(self, **kwargs):
        return self.repo.list_scores(**kwargs)

    def seed(self) -> dict:
        """Synthetic baseline for one invented account, labelled."""
        start = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        for i in range(30):
            self.score({"account_id": "synthetic-acct-1",
                        "timestamp": (start + timedelta(days=i % 10, hours=i % 5)).isoformat(),
                        "amount": 40.0 + (i % 7), "category": "groceries",
                        "merchant": "synthetic-grocery-merchant"})
        anomaly = self.score({"account_id": "synthetic-acct-1",
                              "timestamp": "2026-01-20T03:00:00+00:00",
                              "amount": 800.0, "category": "gift_cards",
                              "merchant": "synthetic-giftcard-merchant"})
        return {"synthetic": True, "baseline_transactions": 30,
                "anomaly_flagged": anomaly["flagged"],
                "anomaly_score": anomaly["score"]}

    def evaluate_synthetic(self, seed: int = 42) -> dict:
        m = evaluate_synthetic_demo(seed=seed)
        detection = m["detected"] / m["anomalies"] if m["anomalies"] else 0.0
        false_alarm = (m["false_alarms"] / m["scored_normals"]
                       if m["scored_normals"] else 0.0)
        flagged = m["detected"] + m["false_alarms"]
        return {"synthetic": True, "seed": seed, "total": m["total"],
                "anomalies": m["anomalies"], "detected": m["detected"],
                "detection_rate": round(detection, 4),
                "scored_normals": m["scored_normals"],
                "false_alarms": m["false_alarms"],
                "false_alarm_rate": round(false_alarm, 4),
                "precision": round(m["detected"] / flagged, 4) if flagged else 0.0,
                "by_kind": {k: {"detected": m["by_kind_detected"].get(k, 0),
                                "total": v} for k, v in m["by_kind_total"].items()}}

    def health(self):
        return {"status": "ok", **self.repo.stats()}

    def metrics_snapshot(self):
        return {**self.metrics.snapshot(), **self.repo.stats()}
