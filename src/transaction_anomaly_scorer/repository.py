"""SQLite persistence: scored results and per-account baseline state.

Baselines are the product here; losing them on restart means every account
goes back to cold start. State is stored as the baseline transactions
themselves (bounded by the rolling window), so restoring is exact.
"""
from __future__ import annotations
import json
import sqlite3
import threading
from pathlib import Path
from .errors import ValidationError

class AnomalyRepository:
    def __init__(self, db_path: str = ":memory:") -> None:
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS scores (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL, score REAL NOT NULL,
                    flagged INTEGER NOT NULL, confidence TEXT NOT NULL,
                    baseline_size INTEGER NOT NULL, factors_json TEXT NOT NULL,
                    txn_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')));
                CREATE INDEX IF NOT EXISTS idx_scores_account
                    ON scores(account_id, id);
                CREATE TABLE IF NOT EXISTS baseline_state (
                    account_id TEXT PRIMARY KEY, state_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT (datetime('now')));
            """)

    def save_score(self, result: dict, txn: dict) -> int:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO scores(account_id, score, flagged, confidence,"
                " baseline_size, factors_json, txn_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (result["account_id"], result["score"], int(result["flagged"]),
                 result["confidence"], result["baseline_size"],
                 json.dumps(result["factors"]), json.dumps(txn)))
            return cur.lastrowid

    def list_scores(self, *, account_id=None, flagged=None, limit=50, offset=0) -> dict:
        if limit < 1 or offset < 0:
            raise ValidationError("limit must be positive and offset non-negative")
        clauses, params = [], []
        if account_id is not None:
            clauses.append("account_id = ?"); params.append(account_id)
        if flagged is not None:
            clauses.append("flagged = ?"); params.append(int(flagged))
        where = " AND ".join(clauses) or "1=1"
        with self._lock:
            total = self._conn.execute(
                f"SELECT COUNT(*) FROM scores WHERE {where}", params).fetchone()[0]
            rows = self._conn.execute(
                f"SELECT * FROM scores WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset]).fetchall()
        items = [{"id": r["id"], "account_id": r["account_id"], "score": r["score"],
                  "flagged": bool(r["flagged"]), "confidence": r["confidence"],
                  "baseline_size": r["baseline_size"],
                  "factors": json.loads(r["factors_json"]),
                  "transaction": json.loads(r["txn_json"]),
                  "created_at": r["created_at"]} for r in rows]
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    def save_state(self, state: dict) -> None:
        with self._lock, self._conn:
            for account, rows in state.items():
                self._conn.execute(
                    "INSERT INTO baseline_state(account_id, state_json) VALUES (?, ?)"
                    " ON CONFLICT(account_id) DO UPDATE SET"
                    " state_json=excluded.state_json, updated_at=datetime('now')",
                    (account, json.dumps(rows)))

    def load_state(self) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT account_id, state_json FROM baseline_state").fetchall()
        return {r["account_id"]: json.loads(r["state_json"]) for r in rows}

    def delete_account(self, account_id: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM baseline_state WHERE account_id = ?", (account_id,))
            return cur.rowcount > 0

    def stats(self) -> dict:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0]
            flagged = self._conn.execute(
                "SELECT COUNT(*) FROM scores WHERE flagged = 1").fetchone()[0]
            accounts = self._conn.execute(
                "SELECT COUNT(*) FROM baseline_state").fetchone()[0]
        return {"scores": total, "flagged": flagged, "accounts_with_baseline": accounts}

    def close(self):
        with self._lock:
            self._conn.close()
