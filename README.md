# Transaction Anomaly Scorer

I wanted an anomaly scorer I could explain to the person whose card just
got declined: every account gets its own rolling baseline, every new
transaction is scored against that account's own history, and every flag
comes with the contributing factors in plain language. No ML model, no
training data, no score I cannot decompose.

Python 3.11+, standard library only.

## How it works

```
  transaction --> per-account rolling baseline (unflagged txns only)
              --> amount factor:    z-score on log amount vs baseline
              --> category factor:  unseen / rare merchant category
              --> hour factor:      activity share of this hour (+-1h)
              --> frequency factor: burst vs typical hourly rate
              --> score = sum of factors, flag at >= 2.0, factors returned
```

Details that matter:

- **Flagged transactions never update the baseline.** Otherwise one fraud
  burst teaches the baseline that fraud is normal and the second identical
  transaction sails through. There is a regression test for exactly that.
- **Cold start is silent.** Fewer than 20 baseline transactions means low
  confidence and no flag, ever. A new account's first big purchase is not
  evidence of anything yet.
- **Novelty evidence scales with baseline size.** My first version scored
  an unseen hour at full weight from transaction 21, and the demo measured
  a 20.49% false alarm rate: legitimate active hours that simply had not
  been sampled yet flagged, and the contamination guard then stopped the
  baseline from ever learning them. An unseen category in 20 transactions
  is probably unsampled; unseen in 200, it is real evidence. The novelty
  score now scales by `n / (n + 15)`, and the hour factor looks at the
  neighbouring hours too, because an unseen hour flanked by busy hours is
  a sampling gap, not an anomaly. That took false alarms to 0.17%.
- **Amount is scored on log scale.** Spending is roughly lognormal; a raw
  z-score lets a few big purchases inflate the standard deviation until
  nothing looks unusual. Only unusually *large* amounts contribute.
- **Every result explains itself.** `ScoreResult.factors` lists each
  factor's contribution and detail ("hour 02:00 and its neighbours never
  seen for this account"), sorted by contribution, summing to the score.

## Quickstart

```bash
python scripts/demo.py                       # labelled synthetic evaluation
PYTHONPATH=src python -m transaction_anomaly_scorer   # same demo
PYTHONPATH=src python -m unittest discover -s tests -v
```

```python
from transaction_anomaly_scorer import AnomalyScorer, Transaction

scorer = AnomalyScorer()
result = scorer.score(txn)          # folds into baseline unless flagged
if result.flagged:
    print(result.explain())         # score + contributing factors
```

Tuning lives in `ScorerConfig`: cold-start minimum (20), flag threshold
(2.0), baseline window (500), and the per-factor weights.

## Demo, measured

All demo data is **synthetic**: 12 invented accounts with invented
spending patterns (lognormal amounts, a fixed active-hours window, 4-6
usual categories each) over 60 days, plus 72 injected, labelled anomalies
(24 amount outliers at 8-20x the account median, 24 odd-hour transactions
at 01:00-04:59, 24 category jumps to categories the account never uses).
Anomalies start on day 20 so every account has a real baseline first.
Seeded, so it reproduces exactly. Real output:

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
Example flagged anomalies, with contributing factors:
  synthetic-acct-10 odd_hour: score 2.18: hour +2.18 (hour 02:00 and its neighbours never seen for this account); amount +0.00 ($76.81 vs baseline mean $121.70 (std $44.68), log-amount z=-1.11); category +0.00 (category 'pharmacy' is 13.0% of baseline); frequency +0.00 (1 transaction(s) in the last hour, typical 0.16/hour)
  synthetic-acct-09 odd_hour: score 2.17: hour +2.17 (hour 03:00 and its neighbours never seen for this account); amount +0.00 ($21.47 vs baseline mean $43.69 (std $19.53), log-amount z=-1.47); category +0.00 (category 'pharmacy' is 26.7% of baseline); frequency +0.00 (1 transaction(s) in the last hour, typical 0.16/hour)
  synthetic-acct-04 amount_outlier: score 2.99: amount +2.99 ($363.63 vs baseline mean $39.48 (std $20.03), log-amount z=4.99); category +0.00 (category 'subscriptions' is 19.6% of baseline); hour +0.00 (hour 16:00 is 9.8% of baseline activity); frequency +0.00 (1 transaction(s) in the last hour, typical 0.18/hour)
```

The false alarm rate is measured only over normal transactions that were
actually scored (past cold start), so the silent warm-up period does not
flatter it. 100% detection sounds better than it is: the injected
anomalies are blatant by construction, and a scorer tuned to catch them
is the easy part. The 0.17% false alarm rate is the number I actually
care about here, and even that is on synthetic behaviour far tidier than
real spending.

17 tests cover cold start, each anomaly kind, the contamination guard
(including the second-identical-fraud regression), account isolation,
frequency bursts, explainability (factors sorted, summing to the score),
deterministic labelled generation, and the measured rates above.

## Limitations

- Synthetic data, synthetic anomalies. Real fraud is adversarial and
  subtle: an amount-only flag needs a log-amount z of about 3.3, roughly
  4-5x the account's typical spend, so a careful thief spending 2x at a
  usual hour in a usual category walks straight past this.
- No concept drift handling beyond the rolling 500-transaction window. A
  genuine life change (new job, new city, travel) looks exactly like the
  anomalies this flags, and because flagged transactions never enter the
  baseline, a permanent behaviour change flags forever until someone
  resets or force-feeds the baseline. That is the contamination guard's
  cost, paid deliberately.
- Cold start learns blindly: the first 20 transactions enter the baseline
  unscored, so fraud in a brand-new account poisons its own baseline.
- One score per transaction, no sequence or merchant-level modelling, no
  cross-account signals (the same card-testing pattern across 50 accounts
  is invisible here), and no alerting or case-management integration.
  It returns a score and its reasons; acting on them is the caller's job.
