"""python -m transaction_anomaly_scorer [demo|serve|seed|evaluate|score-file|summary|reset]"""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
