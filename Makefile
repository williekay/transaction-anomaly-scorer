.PHONY: test demo serve seed docker-build docker-run clean
test:
	PYTHONPATH=src python3 -m unittest discover -s tests -v
demo:
	python3 scripts/demo.py
serve:
	PYTHONPATH=src python3 -m transaction_anomaly_scorer serve
seed:
	PYTHONPATH=src python3 -m transaction_anomaly_scorer seed
docker-build:
	docker build -t transaction-anomaly-scorer .
docker-run:
	docker compose up --build
clean:
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
