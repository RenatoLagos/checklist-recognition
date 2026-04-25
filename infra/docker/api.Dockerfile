# syntax=docker/dockerfile:1.7
#
# Daymark API — FastAPI backend (Python 3.12).
#
# Build context: repository root (see docker-compose.yml → api.build.context = ../..).
# All COPY paths below are therefore relative to the repo root.
#
# Multi-stage layout:
#   - builder: resolves dependencies with `uv` into a self-contained venv at /opt/venv.
#   - runtime: slim base with only the OS libs WeasyPrint / ZBar / OpenCV need at run time,
#              plus the prebuilt venv copied over.
#
# System-dep rationale (see ADR-003 in design):
#   WeasyPrint → libpango-1.0-0, libpangoft2-1.0-0, libcairo2, libgdk-pixbuf-2.0-0,
#                libffi-dev, shared-mime-info, fonts-liberation
#   ZBar       → zbar-tools, libzbar0
#   OpenCV     → libgl1, libglib2.0-0

ARG PYTHON_VERSION=3.12

# ---------- Stage 1: builder ----------
FROM python:${PYTHON_VERSION}-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH

# Build-time system deps: compilers for any wheels that need them, plus the runtime
# libs so editable installs / import-time checks don't blow up during `uv sync`.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        build-essential \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libcairo2 \
        libgdk-pixbuf-2.0-0 \
        libffi-dev \
        shared-mime-info \
        fonts-liberation \
        zbar-tools \
        libzbar0 \
        libgl1 \
        libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

# Install uv (fast resolver). Pin via pip for reproducibility.
RUN pip install --no-cache-dir "uv>=0.4.0,<1.0.0"

WORKDIR /app

# Copy only the manifest first so dependency resolution is cached independently
# of application source changes. README is required because pyproject.toml
# declares `readme = "README.md"` and hatchling validates it exists at build time.
COPY apps/api/pyproject.toml /app/pyproject.toml
COPY apps/api/README.md /app/README.md

# Create venv. uv reads `[project].dependencies` from pyproject.toml and
# installs them (without dev extras) when we later run `uv pip install .`.
RUN uv venv /opt/venv

# Copy application source last — this is the layer that changes most often.
# (We need the package source on disk BEFORE `uv pip install .` because
# hatchling builds a wheel from it.)
COPY apps/api/daymark_api /app/daymark_api

# Monorepo sibling: the PDF renderer is a uv workspace path dep
# (see apps/api/pyproject.toml → [tool.uv.sources].daymark-pdf-engine).
# It MUST land on disk BEFORE `uv pip install .[dev]` so the editable
# install can point at a real directory. The path in pyproject.toml
# (`./services/pdf_engine`) resolves relative to /app/pyproject.toml,
# so the renderer must live at /app/services/pdf_engine.
COPY services/pdf_engine /app/services/pdf_engine

# Same pattern for the scan engine (M7 / ADR-038). System libs (libzbar0,
# libgl1, libglib2.0-0) are already installed above. Package body is
# empty in M7 Phase 1 but the editable install still needs the path on
# disk so the .pth file resolves at import time.
COPY services/scan_engine /app/services/scan_engine

# Install the project + its runtime deps AND the dev extras (pytest,
# pytest-asyncio, httpx, asgi-lifespan, ruff, mypy) so `make test-api`
# can exec pytest inside this container. The image is local/dev-only;
# when we need a lean prod image later, split into a separate stage
# that omits `[dev]`.
RUN uv pip install --python /opt/venv/bin/python ".[dev]"

# ---------- Stage 2: runtime ----------
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PORT=8000

# Runtime-only system libs. Keep this list tight — anything not imported at run time
# belongs in the builder stage, not here.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libcairo2 \
        libgdk-pixbuf-2.0-0 \
        libffi-dev \
        shared-mime-info \
        fonts-liberation \
        zbar-tools \
        libzbar0 \
        libgl1 \
        libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

# Non-root user. UID 1000 keeps the bind-mounted ./data writable on Linux hosts
# where the developer's UID is typically 1000 as well.
RUN groupadd --system --gid 1000 app \
 && useradd  --system --uid 1000 --gid app --home-dir /app --shell /usr/sbin/nologin app

WORKDIR /app

# Prebuilt virtualenv from the builder stage.
COPY --from=builder /opt/venv /opt/venv

# Application source (installed into the venv, but also kept on disk so stack
# traces and uvicorn --reload work if someone wants to poke at the container).
COPY --from=builder /app/daymark_api /app/daymark_api

# Monorepo sibling kept on disk for the runtime. The editable install of
# `daymark-pdf-engine` dropped a `.pth` pointer into /opt/venv/lib/... during
# the builder stage; that pointer references /app/services/pdf_engine on
# disk, so Python needs the source tree here at runtime too or imports fail.
COPY --from=builder /app/services /app/services

# Alembic assets. The builder doesn't need these (hatchling builds a wheel
# from `daymark_api/` alone; alembic is pulled in as a runtime dep by
# pyproject.toml), but `make db-migrate` runs `alembic upgrade head` inside
# the running container — which needs `alembic.ini` + the `alembic/` dir
# (env.py, versions/) at WORKDIR so the CLI can find the config and scripts.
COPY apps/api/alembic.ini /app/alembic.ini
COPY apps/api/alembic /app/alembic

# Test assets. Required for `make test-api` (pytest runs inside the
# container and needs both conftest + test files + the pyproject section
# [tool.pytest.ini_options]).
COPY --from=builder /app/pyproject.toml /app/pyproject.toml
COPY apps/api/tests /app/tests

# Writable data mount (compose mounts the host ./data here).
RUN mkdir -p /app/data && chown -R app:app /app

USER app

EXPOSE 8000

# Healthcheck uses Python stdlib only — there is no curl/wget in slim images and
# we don't want to pull one in just for this.
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request, sys; \
sys.exit(0) if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3).status == 200 else sys.exit(1)" \
    || exit 1

CMD ["uvicorn", "daymark_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
