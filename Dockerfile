# Multi-stage build for Render (PORT injected), the Caddy VM stack, and local Docker Compose.

# Stage 1: Build React + shadcn/ui + Three.js production bundle
FROM node:22-slim AS web-builder
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web ./
RUN npm run build

# Stage 2: FastAPI + Playwright Chromium runtime (non-root UID 1000 for HF Spaces)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    HEADLESS=1 \
    CHROMIUM_NO_SANDBOX=1 \
    WEB_DIST_DIR=/app/web_dist \
    DATA_DIR=/data/sessions \
    PORT=7860

WORKDIR /app

RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY apps/worker/pyproject.toml ./
COPY apps/worker/crm_agent ./crm_agent
COPY --from=web-builder /web/dist ./web_dist

RUN pip install --no-cache-dir . \
 && python -m playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 app \
 && mkdir -p /data/sessions \
 && chown -R app:app /data /app

USER app
EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"7860\")}/healthz', timeout=4)"

CMD ["sh", "-c", "uvicorn crm_agent.app:default_app --factory --host 0.0.0.0 --port ${PORT:-7860} --proxy-headers"]
