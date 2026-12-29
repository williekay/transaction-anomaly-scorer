"""Offline demo: score labelled SYNTHETIC transactions and measure
detection rate and false alarm rate against the known ground truth."""

from __future__ import annotations

from collections import Counter

from .scorer import AnomalyScorer, ScorerConfig
from .synth import ANOMALY_KINDS, generate


def evaluate(seed: int = 42) -> dict:
    """Run the scorer over synthetic data; return measured metrics.

    False alarm rate is measured only over normal transactions that were
    actually scored (baseline at or above the cold-start minimum), so the
    silent cold-start period does not flatter the number.
    """
    data = generate(seed=seed)
    scorer = AnomalyScorer(ScorerConfig())
    anomalies = detected = 0
    scored_normals = false_alarms = cold_start = 0
    by_kind_total: Counter[str] = Counter()
    by_kind_detected: Counter[str] = Counter()
    examples: list[str] = []

    for txn in data.transactions:
        result = scorer.score(txn)
        if result.confidence == "low":
            cold_start += 1
        if txn.is_anomaly:
            anomalies += 1
            by_kind_total[txn.anomaly_kind] += 1
            if result.flagged:
                detected += 1
                by_kind_detected[txn.anomaly_kind] += 1
                if len(examples) < 3:
                    examples.append(
                        f"  {txn.account_id} {txn.anomaly_kind}: "
                        f"{result.explain()}"
                    )
        elif result.confidence != "low":
            scored_normals += 1
            if result.flagged:
                false_alarms += 1

    return {
        "accounts": data.accounts,
        "days": data.days,
        "total": len(data.transactions),
        "anomalies": anomalies,
        "detected": detected,
        "scored_normals": scored_normals,
        "false_alarms": false_alarms,
        "cold_start": cold_start,
        "by_kind_total": dict(by_kind_total),
        "by_kind_detected": dict(by_kind_detected),
        "examples": examples,
    }


def run_demo() -> None:
    m = evaluate()
    detection = m["detected"] / m["anomalies"] if m["anomalies"] else 0.0
    false_alarm = (
        m["false_alarms"] / m["scored_normals"] if m["scored_normals"] else 0.0
    )
    flagged_total = m["detected"] + m["false_alarms"]
    precision = m["detected"] / flagged_total if flagged_total else 0.0

    print("SYNTHETIC data only: invented accounts, injected labelled anomalies.")
    print(
        f"Generated {m['total']} synthetic transactions for {m['accounts']} "
        f"accounts over {m['days']} days (seed 42)"
    )
    print(
        f"Cold-start transactions (low confidence, never flagged): "
        f"{m['cold_start']}"
    )
    print(
        f"Injected anomalies: {m['anomalies']}, detected: {m['detected']} "
        f"(detection rate {detection:.1%})"
    )
    for kind in ANOMALY_KINDS:
        total = m["by_kind_total"].get(kind, 0)
        hit = m["by_kind_detected"].get(kind, 0)
        rate = hit / total if total else 0.0
        print(f"  {kind}: {hit}/{total} ({rate:.1%})")
    print(
        f"Scored normal transactions: {m['scored_normals']}, "
        f"false alarms: {m['false_alarms']} "
        f"(false alarm rate {false_alarm:.2%})"
    )
    print(f"Precision on flagged transactions: {precision:.1%}")
    print("Example flagged anomalies, with contributing factors:")
    for line in m["examples"]:
        print(line)


if __name__ == "__main__":
    run_demo()
