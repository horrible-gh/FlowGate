# FlowGate — container image (FastAPI API + built Vue client in one process)
#
# Mirrors what setup.sh does on a host, but baked into an image:
#   1. build the client (client_gui/dist, same-origin API base = /flowgate): the /app SPA
#      plus the sign-in page (login.html) the server returns for / and /login. A failed
#      client build leaves dist empty instead of failing the image (F143 NF-1)
#   2. build the help site (manual/dist); a failed build leaves it empty as well
#   3. install the Python server + dependencies
#   4. run uvicorn, which also serves the built client as static files
#
# Persistent state (SQLite DB, document storage, generated secrets) lives under
# /data — mount a volume there (see docker-compose.yml). The image itself is
# stateless and safe to rebuild/replace.

# ── Stage 1: client (client_gui/dist) ──────────────────────────────────────────
# F143 NF-1: the install screen is a server template and must come up even when the client
# build fails, so an npm install/build error no longer stops the image. The stage then
# ships an empty dist and prints a WARNING; the server answers 404 for client pages (and
# the HEALTHCHECK on "/" fails) until the image is rebuilt with a working client.
FROM node:20-slim AS client-gui-build
WORKDIR /build/client_gui
COPY client_gui/package.json client_gui/package-lock.json* ./
RUN npm install || touch /build/client-build-failed
COPY client_gui/ ./
# The Vite notice plugin reads the repository root, one level above client_gui.
COPY LICENSE THIRD_PARTY_NOTICES.md /build/
COPY third_party/ /build/third_party/
RUN printf 'VITE_API_BASE_URL=/flowgate\n' > .env.production.local \
    && if [ ! -e /build/client-build-failed ] && npm run build; then :; else \
        echo "WARNING: client build failed; the image ships without client_gui/dist (install screen still works)"; \
        rm -rf dist && mkdir -p dist; fi

# ── Stage 2: help site (manual/dist) ──────────────────────────────────────────
FROM node:20-slim AS manual-build
WORKDIR /build/manual
COPY manual/package.json manual/package-lock.json ./
RUN npm ci --include=dev || touch /build/manual-build-failed
COPY manual/ ./
RUN if [ ! -e /build/manual-build-failed ] && npm run build; then :; else \
        echo "WARNING: help site build failed; the image ships without the help pages"; \
        rm -rf dist && mkdir -p dist; fi

# ── Stage 3: Python runtime ─────────────────────────────────────────────────
FROM python:3.12-slim AS runtime

# Keep Python lean and unbuffered (logs flush immediately to `docker logs`).
# The logins of Claude and Codex live on the data volume, so they outlast the container.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    FLOWGATE_STORAGE_DIR=/data \
    CLAUDE_CONFIG_DIR=/data/ai-login/claude \
    CODEX_HOME=/data/ai-login/codex

WORKDIR /app

# git — required by the project git integration (0115 L0006 E1): connection
# tests, group worktrees, and merge/push finalize all shell out to git.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# Python dependencies (separate layer so source edits don't re-install deps).
COPY server/requirements.txt ./server/requirements.txt
RUN pip install --upgrade pip \
    && pip install -r server/requirements.txt

# Project and third-party notices; retain installed Python dist-info licenses.
COPY LICENSE THIRD_PARTY_NOTICES.md ./
COPY third_party/ ./third_party/

# Server source.
COPY server/ ./server/

# Built client from stage 1 (main.py resolves ../../client_gui/dist relative to
# server/routers, i.e. /app/client_gui/dist — see server/routers/main.py's _CLIENT_GUI_DIST).
COPY --from=client-gui-build /build/client_gui/dist ./client_gui/dist

# Help site from stage 2, at the place it has in the repository.
COPY --from=manual-build /build/manual/dist ./manual/dist

# Entrypoint: materialize/persist secrets, wait for a networked DB, optionally
# seed an admin, then exec uvicorn.
COPY deploy/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# Commit id reported as build_id (the image has no .git). Declared after every RUN, so a new
# commit id does not invalidate the cached install layers. Left empty: build_id is "(unknown)".
ARG APP_BUILD_ID=""
ENV APP_BUILD_ID=${APP_BUILD_ID}

# Persistent state (SQLite DB + document storage + secrets) — declare as a
# volume so it isn't baked into the image layer.
VOLUME ["/data"]

# uvicorn resolves static/ and client_gui/dist relative to server/, so run there.
WORKDIR /app/server

EXPOSE 8089

# Same-origin liveness probe: "/" serves the sign-in page (login.html) once dist is mounted.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8089/', timeout=4)" || exit 1

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
# --timeout-graceful-shutdown: backstop so a stuck in-flight request (e.g. a
# long-lived SSE stream) cannot block container shutdown indefinitely (group
# 0102 R0001); the app-level shutdown_event is the primary, immediate mechanism.
CMD ["python", "-m", "uvicorn", "routers.main:app", "--host", "0.0.0.0", "--port", "8089", "--timeout-graceful-shutdown", "3"]
