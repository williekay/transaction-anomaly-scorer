"""CLI: demo (default), serve, seed, evaluate, score-file, summary, reset."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from .api import serve_api
from .config import AppConfig
from .demo import run_demo
from .errors import AppError
from .service import AnomalyService

def build_parser():
    parser = argparse.ArgumentParser(prog="transaction-anomaly-scorer")
    parser.add_argument("--config"); parser.add_argument("--db")
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve"); serve.add_argument("--host"); serve.add_argument("--port", type=int)
    sub.add_parser("demo"); sub.add_parser("seed")
    ev = sub.add_parser("evaluate"); ev.add_argument("--seed", type=int, default=42)
    score = sub.add_parser("score-file"); score.add_argument("path")
    summary = sub.add_parser("summary"); summary.add_argument("account_id")
    reset = sub.add_parser("reset"); reset.add_argument("account_id")
    scores = sub.add_parser("scores"); scores.add_argument("--account"); scores.add_argument("--flagged", action="store_true")
    return parser

def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command in (None, "demo"):
            run_demo(); return 0
        config = AppConfig.load(args.config, db_path=args.db)
        service = AnomalyService(config)
        if args.command == "serve":
            serve_api(service, args.host or config.host, args.port or config.port)
        elif args.command == "seed":
            print(json.dumps(service.seed(), indent=2))
        elif args.command == "evaluate":
            print(json.dumps(service.evaluate_synthetic(args.seed), indent=2))
        elif args.command == "score-file":
            items = [json.loads(line) for line in
                     Path(args.path).read_text(encoding="utf-8").splitlines() if line.strip()]
            print(json.dumps(service.score_batch(items), indent=2))
        elif args.command == "summary":
            print(json.dumps(service.summary(args.account_id), indent=2))
        elif args.command == "reset":
            print(json.dumps(service.reset(args.account_id), indent=2))
        elif args.command == "scores":
            print(json.dumps(service.list_scores(
                account_id=args.account, flagged=True if args.flagged else None), indent=2))
        return 0
    except AppError as exc:
        print(f"error: {exc}", file=sys.stderr); return 2

if __name__ == "__main__":
    raise SystemExit(main())
