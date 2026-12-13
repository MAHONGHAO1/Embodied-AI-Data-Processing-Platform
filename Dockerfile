# syntax=docker/dockerfile:1
# Linux container for the local single-user workbench. Publish on host loopback (127.0.0.1:8765:8765).
FROM node:24-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS runtime
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    ROBODATA_WEB_HOST=0.0.0.0 \
    ROBODATA_WEB_PORT=8765 \
    ROBODATA_ALLOW_REMOTE_BROWSE=1 \
    ROBODATA_HOME=/app/work \
    PYTHONUNBUFFERED=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --extra all --no-install-project
COPY robodata ./robodata
COPY fixtures ./fixtures
COPY --from=frontend /build/dist ./robodata/_frontend_dist
RUN uv sync --locked --no-dev --extra all --no-editable \
    && rm -rf ./robodata ./pyproject.toml ./uv.lock
RUN mkdir -p /app/work /app/data /app/reports \
    && useradd --create-home --uid 10001 robodata \
    && chown -R robodata:robodata /app \
    && chmod -R 0777 /app/work /app/data /app/reports
USER robodata
EXPOSE 8765
HEALTHCHECK --interval=10s --timeout=3s --retries=6 \
  CMD ["/app/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=2)"]
# Publish with: docker run --rm -p 127.0.0.1:8765:8765 robodata-workbench
CMD ["/app/.venv/bin/python", "-m", "robodata.web"]
