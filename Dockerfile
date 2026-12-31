# The clinic agent as one container: FastAPI + LangGraph + the scheduler.
# Build:  docker build -t clinic-agent .
# Run:    docker run -p 8000:8000 -e DEMO_SEED=1 clinic-agent      then open http://localhost:8000/owner
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000 \
    EMBEDDINGS=hash \
    QDRANT_PATH=/app/qdrant_data \
    SCHEDULER_ENABLED=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN useradd --create-home --uid 10001 app && mkdir -p /app/qdrant_data && chown -R app /app
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=4)"
# One worker on purpose: the scheduler thread, the per-patient locks and the flood limit live in
# this process. Run more containers only after moving those to Postgres (see docs/DEPLOY.md).
CMD ["sh", "-c", "python -m scripts.prestart && exec uvicorn app.api:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
