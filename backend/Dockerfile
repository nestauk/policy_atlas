# syntax=docker/dockerfile:1

# Ported from v2's two-stage uv image. v3's locked production dependencies
# have Linux wheels, so no compiler or OpenMP runtime packages are required.
FROM python:3.12-slim AS builder

# Pinned minor (review finding, 026 step 7): :latest is a moving tag straight
# into the production image build.
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /uvx /usr/local/bin/

WORKDIR /app

COPY pyproject.toml uv.lock ./

# Cache locked production dependencies separately from application source.
# `--no-group ops` (task 033, approved Dockerfile change): the operator CLI's
# boto3/botocore are a DEFAULT group (pyproject `[tool.uv] default-groups`) so
# tests, mypy and pip-audit reach them — the image opts out. `--no-dev` drops only
# `dev`, so this flag is load-bearing, and it must appear on BOTH sync
# invocations: the second one re-resolves the environment and would reinstate the
# group, shipping boto3 while the declaration says otherwise.
RUN uv sync --no-dev --no-group ops --no-install-project --frozen

COPY . .

# deploy.sh builds the ops pages into backend/ops-ui/ before this image build
# (task 065 B3, plan P1). The API uses this image too and never reads it.
RUN mkdir -p /app/ops-ui

# Install the src-layout project itself into the virtual environment.
RUN uv sync --no-dev --no-group ops --frozen


FROM python:3.12-slim

# useradd makes the home directory private (mode 700). AWS Lambda runs a container image
# as its own user, not the image's USER, so the ingest function could not enter /app and
# never started (emulator check, task 057). chmod 755: world-readable, no write; the venv
# and the source are read-only at runtime anyway.
RUN groupadd --system app && useradd --system --gid app --create-home --home-dir /app app \
    && chmod 755 /app

WORKDIR /app

COPY --from=builder --chown=app:app /app/.venv ./.venv
COPY --from=builder --chown=app:app /app/src ./src
COPY --from=builder --chown=app:app /app/alembic ./alembic
COPY --from=builder --chown=app:app /app/alembic.ini ./alembic.ini
COPY --from=builder --chown=app:app /app/ops-ui ./ops-ui

# Compile every Python file to bytecode once, at build time (task 057, N13).
# Without this, each fresh container (an API task or an ingest function) compiles
# about 6,500 files on its first import: 6 to 8 s of cold start, 2 to 4 s with
# the bytecode shipped. The laptop's own bytecode is kept out by .dockerignore.
RUN python -m compileall -q /app/.venv /app/src

ENV PATH="/app/.venv/bin:$PATH"
# Log and metric lines go out as they are written: none is held in a buffer when the process stops.
ENV PYTHONUNBUFFERED=1

# The release number (scripts/deploy.sh passes the deploy workflow's run
# number, which only grows). A worker that sees a newer release running stops
# taking runs and drains.
ARG RELEASE=0
ENV RELEASE=${RELEASE}

EXPOSE 8000

USER app

# The load balancer keeps idle connections open for 120 s, but uvicorn's default
# is 5 s, which closed them first and caused 502 errors; 125 s outlasts the
# balancer. --proxy-headers gives the real client address (from X-Forwarded-For,
# trusted only from FORWARDED_ALLOW_IPS). --no-server-header stops the
# "server: uvicorn" response header. --timeout-graceful-shutdown 100: on the stop
# signal the server waits at most 100 s for open requests, so its shutdown code
# (runs stopped at a step end, traces flushed) runs inside the 120 s stop time.
CMD ["uvicorn", "policy_atlas.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--timeout-keep-alive", "125", "--timeout-graceful-shutdown", "100", "--proxy-headers", "--no-server-header"]
