# Per-account statistical transaction anomaly scoring. Stdlib only, so the image is just Python + source.
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    ANOMALY_HOST=0.0.0.0 \
    ANOMALY_PORT=8082 \
    ANOMALY_DB_PATH=/data/app.db
COPY pyproject.toml README.md ./
COPY src ./src
RUN useradd --create-home appuser && mkdir -p /data && chown appuser /data
RUN chmod -R a+rX /app
USER appuser
VOLUME ["/data"]
EXPOSE 8082
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,os; urllib.request.urlopen('http://127.0.0.1:'+os.environ['ANOMALY_PORT']+'/health')"
CMD ["python", "-m", "transaction_anomaly_scorer", "serve"]
