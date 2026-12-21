# Voice CRM agent: FastAPI server + Playwright Chromium, runs as a non-root user.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    HEADLESS=1 \
    CHROMIUM_NO_SANDBOX=1 \
    DATA_DIR=/data/sessions

WORKDIR /app

# Playwright's bundled Node driver needs libatomic before it can install browsers.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY crm_agent ./crm_agent

RUN pip install --no-cache-dir . \
 && python -m playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 app \
 && mkdir -p /data/sessions \
 && chown -R app:app /data /app

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"

CMD ["uvicorn", "crm_agent.app:default_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
