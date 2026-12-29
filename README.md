# Transaction Anomaly Scorer

I wanted an anomaly scorer I could explain to the person whose card just
got declined: every account gets its own rolling baseline, every new
transaction is scored against that account's own history, and every flag
comes with the contributing factors in plain language. No ML model, no
training data, no score I cannot decompose. Baselines and scored results
persist in SQLite, so a restart does not send every account back to cold
start.

Python 3.11+, standard library only.

## How it works

```mermaid
flowchart TD
    Client --> API[api.py /score /scores /accounts/id/summary /evaluate]
    CLI[cli.py] --> Service
    API --> Service[service.py validation, persistence, reset/force-feed]
    Service --> Scorer[scorer.py AnomalyScorer: rolling baseline, 6 factors]
    Service --> Repo[repository.py SQLite scores + baseline state]
    Service --> Eval[demo.py + synth.py labelled SYNTHETIC evaluation]
    Config[config.py env/JSON] --> Service
```

```
  transaction --> per-account rolling baseline (unflagged txns only)
              --> amount:    z-score on log amount vs baseline
              --> category:  unseen / rare merchant category
              --> merchant:  unseen merchant in a known category
              --> hour:      activity share of this hour (+-1h)
              --> weekday:   unseen weekday
              --> frequency: burst vs typical hourly rate
              --> score = sum of factors, flag at >= 2.0, factors returned
```

- **Flagged transactions never update the baseline**, or one fraud burst
  teaches the baseline that fraud is normal (regression-tested). Escape
  hatches are deliberate: `reset` after a life change, `force-feed` for
  analyst-confirmed legitimate behaviour.
- **Cold start is silent**: under 20 baseline transactions, low confidence,
  never flag.
- **Novelty scales with baseline size** (`n/(n+15)`); the hour factor looks
  at neighbours, since an unseen hour flanked by busy hours is a sampling
  gap, not an anomaly.
- **Merchant novelty only counts inside a known category.** Counting unseen
  merchant + unseen category double-charged one fact; the contamination
  guard then never let the category in and false alarms went 4 -> 51 on the
  synthetic benchmark. Restricting it restored 4.
- **Log-scale amount**, only unusually large amounts contribute. Factors
  are sorted and sum to the score. Summaries include a drift ratio (newer
  vs older baseline mean) so behaviour change is visible early.

## Quickstart

```bash
python scripts/demo.py                       # labelled synthetic evaluation
PYTHONPATH=src python -m transaction_anomaly_scorer evaluate
PYTHONPATH=src python -m unittest discover -s tests -v   # 43 tests
PYTHONPATH=src python -m transaction_anomaly_scorer seed
PYTHONPATH=src python -m transaction_anomaly_scorer serve  # HTTP API :8082
make test && make demo
docker compose up --build
```

Docker build and run verified Dec 29, 2026: image `williekay/transaction-anomaly-scorer:local` built from this Dockerfile and the container health endpoint returned 200.

Config: `ANOMALY_HOST/PORT/DB_PATH/LOG_LEVEL` or JSON via `--config`.
Tuning in `ScorerConfig`: cold-start minimum (20), threshold (2.0),
baseline window (500), per-factor weights.

## API example (real output)

```bash
$ PYTHONPATH=src python -m transaction_anomaly_scorer --db /tmp/anomaly.db seed
{"synthetic": true, "baseline_transactions": 30,
 "anomaly_flagged": true, "anomaly_score": 8.2667}
$ curl -s localhost:8082/accounts/synthetic-acct-1/summary
{"account_id": "synthetic-acct-1", "baseline_size": 30,
 "amount_mean": 43.0, "categories": ["groceries"], ...}
$ curl -s 'localhost:8082/scores?flagged=1&limit=1'
{"items": [{"account_id": "synthetic-acct-1", "score": 8.2667,
  "flagged": true, "factors": [{"name": "category", ...}, ...]}],
 "total": 1, "limit": 50, "offset": 0}
```

## Demo, measured

All demo data is **synthetic**: 12 invented accounts over 60 days, 72
injected labelled anomalies (24 amount outliers, 24 odd-hour, 24 category
jumps) from day 20 so baselines exist first. Seeded, reproducible, re-run:

```
SYNTHETIC data only: invented accounts, injected labelled anomalies.
Generated 2630 synthetic transactions for 12 accounts over 60 days (seed 42)
Cold-start transactions (low confidence, never flagged): 240
Injected anomalies: 72, detected: 72 (detection rate 100.0%)
  amount_outlier: 24/24 (100.0%)
  odd_hour: 24/24 (100.0%)
  category_jump: 24/24 (100.0%)
Scored normal transactions: 2318, false alarms: 4 (false alarm rate 0.17%)
Precision on flagged transactions: 94.7%
```

False alarm rate counts only normals actually scored past cold start, so
warm-up does not flatter it. 100% detection sounds better than it is: the
anomalies are blatant by construction. The 0.17% false alarm rate is the
number I care about, on synthetic behaviour far tidier than real spending.

## Tests

43 tests, all passing: cold start, each anomaly kind, contamination guard
(including second-identical-fraud), merchant/weekday factors and the
double-count guard, reset/force-feed/summary/export-import, isolation,
frequency bursts, explainability, persistence across restarts, config,
HTTP API end to end, CLI, measured rates.

## Design decisions and tradeoffs

- **Per-account baselines over global thresholds**: $500 is rent for one
  account, a month of groceries for another.
- **Same evidence, charged once** (merchant vs category), learned from a
  measured false-alarm cascade.
- **Baseline state stored as the bounded transactions themselves**, so
  restore after restart is exact, not approximate.

## Limitations

- Synthetic anomalies: a careful thief spending 2x at a usual hour in a
  usual category walks past this.
- No drift handling beyond the rolling window and manual reset/force-feed;
  drift is reported, not auto-adapted.
- Cold start learns blindly; fraud in a new account poisons its baseline.
- No sequence or cross-account signals; acting on flags is the caller's job.

## Roadmap

- Drift-triggered re-warming with analyst confirmation.
- Cross-account card-testing signal shared with the fraud engine.
- Percentile amount factor A/B-tested on the synthetic benchmark.

## License

MIT. See [LICENSE](LICENSE).
