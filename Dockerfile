# Stage 1: board (Node is only ever present here, never on the host)
# Base images are pinned by digest (the tag is for people; Dependabot moves both).
FROM node:22-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build && test -s dist/index.html

# Stage 1b: normal clones retain their revision; archives need no .git directory.
# A worktree's .git file points outside the context: pass build args for its identity.
FROM python:3.12-alpine@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89 AS rev
RUN apk add --no-cache git
WORKDIR /src
COPY . .
ARG SLATE_REV=""
ARG SLATE_COMMIT=""
ARG SLATE_COMMITS_AHEAD=""
RUN python scripts/build_metadata.py --output /build.json --rev "$SLATE_REV" --commit "$SLATE_COMMIT" --commits-ahead "$SLATE_COMMITS_AHEAD"

# Stage 2: the Python environment. uv (pinned; Dependabot moves it) exists only in this stage.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS app
COPY --from=ghcr.io/astral-sh/uv:0.12.6@sha256:88bc6eb1ccd4b82efd0e1b530caffabddf50dc2bf612e66c14ea25b8ee8a4d3d /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY alembic ./alembic
COPY alembic.ini ./
RUN uv sync --frozen --no-dev
COPY --from=web /web/dist ./src/slate/static
COPY --from=rev /build.json ./src/slate/build.json

# Stage 3: runtime, as an unprivileged user. The server's compose file runs it as the host's
# service user instead (deploy/server/compose.yml `user:`), so data/ stays that user's alone.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN useradd --system --uid 10001 --user-group --no-create-home --home-dir /nonexistent slate \
    && install -d -o 10001 -g 10001 -m 0700 /data
COPY --from=app /app /app
WORKDIR /app
USER 10001:10001
# glibc gives each thread its own heap and keeps what is freed in it; two heaps serve them all.
ENV MALLOC_ARENA_MAX=2
ENV PATH="/app/.venv/bin:$PATH" \
    SLATE_DATABASE_PATH=/data/slate.db \
    SLATE_STATIC_DIR=/app/src/slate/static
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')" || exit 1
# exec: uvicorn replaces the shell so SIGTERM reaches it and in-flight work can finish.
CMD ["sh", "-c", "slate migrate && exec slate serve --host 0.0.0.0 --port 8000"]
