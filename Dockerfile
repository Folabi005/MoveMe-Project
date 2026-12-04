FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MOVEME_ENVIRONMENT=production \
    MOVEME_DATABASE_URL=sqlite:////data/moveme.db

WORKDIR /app
RUN addgroup --system moveme && adduser --system --ingroup moveme moveme \
    && mkdir -p /data \
    && chown -R moveme:moveme /data

COPY pyproject.toml README.md ./
COPY moveme ./moveme
COPY migrations ./migrations
COPY alembic.ini ./
RUN pip install --no-cache-dir . \
    && mkdir -p /data

VOLUME ["/data"]

USER moveme
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${PORT:-8000}/health', timeout=3)" || exit 1
CMD ["sh", "-c", "python -m alembic upgrade head && exec python -m uvicorn moveme.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
