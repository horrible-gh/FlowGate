#!/bin/sh
# FlowGate container entrypoint.
#
# The host setup.sh writes a server/.env with generated secrets; in a container
# that file doesn't exist, so this script provides the same guarantees at start:
#   - the install app until the data volume holds INSTALL_LOCK=true, unless the
#     required Settings fields all come from the environment (bare `docker run`
#     shows the install screen); once installed, the saved settings apply
#   - sane defaults for the remaining Settings fields
#   - SECRET_KEY + token pepper generated ONCE and persisted to the data volume
#     (never rotated on restart — JWTs and token hashes depend on them)
#   - SQLite DB path defaulted under the data volume
#   - for a networked DB (mysql/postgres): wait until it accepts connections
#   - optional, idempotent admin bootstrap (SQLite only)
# pydantic reads these from the OS environment (case-insensitive), so no .env
# file is needed inside the container.
set -eu

: "${FLOWGATE_STORAGE_DIR:=/data}"

# load_env_file FILE [override]: export its KEY=value lines. A key the environment already
# sets (non-empty) is kept unless the second argument is "override".
_cr="$(printf '\r')"
load_env_file() {
    while IFS='=' read -r k v || [ -n "$k" ]; do
        case "$k" in ''|[0-9]*|*[!A-Za-z0-9_]*) continue ;; esac
        v="${v%"$_cr"}"
        case "$v" in
            \"*\") v="${v#\"}"; v="${v%\"}" ;;
            \'*\') v="${v#\'}"; v="${v%\'}" ;;
        esac
        if [ "${2:-}" = override ] || [ -z "$(printenv "$k" || true)" ]; then
            export "$k=$v"
        fi
    done < "$1"
}

# ── Install app or FlowGate (F143 FR-7) ──────────────────────────────────────
# No server/.env here: the install result and INSTALL_LOCK live on the data volume, like the
# secrets file. The install screen is skipped when ALLOWED_ORIGIN, SECRET_KEY, CONTEXT and
# DB_TYPE all come from the environment (compose/CI). Otherwise, once installed, the saved
# file wins over the environment: compose fills DB_* defaults that would mask the database
# the wizard tested.
FLOWGATE_INSTALL_ENV_FILE="$FLOWGATE_STORAGE_DIR/.flowgate.env"
export FLOWGATE_STORAGE_DIR FLOWGATE_INSTALL_ENV_FILE
if [ -n "${ALLOWED_ORIGIN:-}" ] && [ -n "${SECRET_KEY:-}" ] && [ -n "${CONTEXT:-}" ] && [ -n "${DB_TYPE:-}" ]; then
    echo "[entrypoint] required values come from the environment; install screen skipped"
elif ( cd "${FLOWGATE_SERVER_DIR:-/app/server}" \
        && python -c 'import sys, install_app; sys.exit(0 if install_app.install_locked() else 1)' ); then
    load_env_file "$FLOWGATE_INSTALL_ENV_FILE" override
else
    mkdir -p "$FLOWGATE_STORAGE_DIR"
    # The default command runs routers.main:app; run install_app:app instead, without the
    # access log (request lines carry ?token=).
    _install=0; _host=""; _port=""; _prev=""
    for _a in "$@"; do
        shift
        if [ "$_a" = "routers.main:app" ]; then _a="install_app:app"; _install=1; fi
        case "$_prev" in --host) _host="$_a" ;; --port) _port="$_a" ;; esac
        case "$_a" in --host=*) _host="${_a#--host=}" ;; --port=*) _port="${_a#--port=}" ;; esac
        _prev="$_a"
        set -- "$@" "$_a"
    done
    if [ "$_install" != 1 ]; then
        echo "[entrypoint] not installed yet; starting: $*"
        exec "$@"
    fi
    # The console address must be where uvicorn listens (uvicorn's defaults when absent).
    _had_host="${FLOWGATE_BIND_HOST+1}"; _old_host="${FLOWGATE_BIND_HOST:-}"
    _had_port="${FLOWGATE_PORT+1}"; _old_port="${FLOWGATE_PORT:-}"
    FLOWGATE_BIND_HOST="${_host:-${UVICORN_HOST:-127.0.0.1}}"
    FLOWGATE_PORT="${_port:-${UVICORN_PORT:-8000}}"
    export FLOWGATE_BIND_HOST FLOWGATE_PORT
    echo "[entrypoint] not installed yet; starting: $* --no-access-log"
    # Not exec: when the wizard finishes, the install app ends and this script starts the main
    # app itself, so the container needs no restart policy. Stop signals go on to the child.
    _stopped=0
    "$@" --no-access-log &
    _pid=$!
    trap '_stopped=1; kill -TERM "$_pid" 2>/dev/null || true' TERM INT
    _rc=0
    wait "$_pid" || _rc=$?
    while kill -0 "$_pid" 2>/dev/null; do    # a trapped signal ends wait before the child does
        _rc=0
        wait "$_pid" || _rc=$?
    done
    trap - TERM INT
    if [ "$_stopped" = 1 ] || ! ( cd "${FLOWGATE_SERVER_DIR:-/app/server}" \
            && python -c 'import sys, install_app; sys.exit(0 if install_app.install_locked() else 1)' ); then
        exit "$_rc"
    fi
    # Installed: run this script again with the original command (the main app).
    if [ -n "$_had_host" ]; then FLOWGATE_BIND_HOST="$_old_host"; else unset FLOWGATE_BIND_HOST; fi
    if [ -n "$_had_port" ]; then FLOWGATE_PORT="$_old_port"; else unset FLOWGATE_PORT; fi
    for _a in "$@"; do
        shift
        if [ "$_a" = "install_app:app" ]; then _a="routers.main:app"; fi
        set -- "$@" "$_a"
    done
    echo "[entrypoint] install finished; starting FlowGate"
    exec "$0" "$@"
fi

# ── Defaults for required config (overridable via -e / compose environment) ──
: "${CONTEXT:=/flowgate}"
: "${ALLOWED_ORIGIN:=}"  # blank fails closed (0371 NR0007 §2); same-origin client unaffected
: "${DB_TYPE:=sqlite3}"
export FLOWGATE_STORAGE_DIR CONTEXT ALLOWED_ORIGIN DB_TYPE

# Compose forwards unset overrides (e.g. `DB_PORT: ${DB_PORT:-}`) as EMPTY
# strings. pydantic would then try to coerce "" into DB_PORT:int and crash on a
# plain SQLite start. Drop empty DB_* overrides so the declared defaults apply.
for _v in DB_HOST DB_PORT DB_USER DB_PASSWORD DB_DATABASE DB_SCHEMA; do
    eval "_val=\${$_v:-}"
    [ -z "$_val" ] && unset "$_v" 2>/dev/null || true
done

mkdir -p "$FLOWGATE_STORAGE_DIR"
SECRETS_FILE="$FLOWGATE_STORAGE_DIR/.flowgate-secrets.env"

# ── Load previously persisted secrets (does not override explicit env) ───────
if [ -f "$SECRETS_FILE" ]; then
    load_env_file "$SECRETS_FILE"
fi

gen() { python -c 'import secrets; print(secrets.token_hex(32))'; }
persist() { printf '%s=%s\n' "$1" "$2" >> "$SECRETS_FILE"; }

# SECRET_KEY — stable across restarts (JWT signing key).
if [ -z "${SECRET_KEY:-}" ]; then
    SECRET_KEY="$(gen)"; export SECRET_KEY; persist SECRET_KEY "$SECRET_KEY"
    echo "[entrypoint] generated a new SECRET_KEY (persisted to the data volume)"
fi

# Token pepper (D020) — token hashes depend on it; never rotate silently.
if [ -z "${FLOWGATE_TOKEN_PEPPER_ACTIVE_ID:-}" ]; then
    FLOWGATE_TOKEN_PEPPER_v1="$(gen)"
    FLOWGATE_TOKEN_PEPPER_ACTIVE_ID="v1"
    export FLOWGATE_TOKEN_PEPPER_v1 FLOWGATE_TOKEN_PEPPER_ACTIVE_ID
    persist FLOWGATE_TOKEN_PEPPER_v1 "$FLOWGATE_TOKEN_PEPPER_v1"
    persist FLOWGATE_TOKEN_PEPPER_ACTIVE_ID "v1"
    echo "[entrypoint] generated a new token pepper (persisted to the data volume)"
fi

# Git credential encryption key (0115 L0006 E5) — base64 32-byte AES key;
# stored git tokens become unreadable if it changes, so persist it once.
if [ -z "${FLOWGATE_GIT_ENCRYPT_KEY:-}" ]; then
    FLOWGATE_GIT_ENCRYPT_KEY="$(python -c 'import os,base64; print(base64.b64encode(os.urandom(32)).decode())')"
    export FLOWGATE_GIT_ENCRYPT_KEY
    persist FLOWGATE_GIT_ENCRYPT_KEY "$FLOWGATE_GIT_ENCRYPT_KEY"
    echo "[entrypoint] generated a new git credential key (persisted to the data volume)"
fi

# TOTP secret encryption key (0273 NR0003 P1-3) — base64 32-byte AES key read by
# flowgate/account/identity/auth/totp_service.py. It was missing from every install path,
# including this one. The server boots fine without it; the failure appears later
# as a RuntimeError the first time a user enrols in 2FA. Persist it once —
# changing it makes already-enrolled secrets unreadable.
if [ -z "${FLOWGATE_TOTP_ENCRYPT_KEY:-}" ]; then
    FLOWGATE_TOTP_ENCRYPT_KEY="$(python -c 'import os,base64; print(base64.b64encode(os.urandom(32)).decode())')"
    export FLOWGATE_TOTP_ENCRYPT_KEY
    persist FLOWGATE_TOTP_ENCRYPT_KEY "$FLOWGATE_TOTP_ENCRYPT_KEY"
    echo "[entrypoint] generated a new TOTP encryption key (persisted to the data volume)"
fi

# AI provider API key encryption (0371 NR0007 §3) — base64 32-byte AES key read by
# flowgate/infra/crypto/api_key.py. ai_providers.api_key used to be stored
# in plaintext; it is now ciphertext, and this key is what reads it back. Persist it
# once and back it up with the DB — losing it means every provider key has to be
# re-entered.
if [ -z "${FLOWGATE_AI_ENCRYPT_KEY:-}" ]; then
    FLOWGATE_AI_ENCRYPT_KEY="$(python -c 'import os,base64; print(base64.b64encode(os.urandom(32)).decode())')"
    export FLOWGATE_AI_ENCRYPT_KEY
    persist FLOWGATE_AI_ENCRYPT_KEY "$FLOWGATE_AI_ENCRYPT_KEY"
    echo "[entrypoint] generated a new AI provider key-encryption key (persisted to the data volume)"
fi
[ -f "$SECRETS_FILE" ] && chmod 600 "$SECRETS_FILE" 2>/dev/null || true

# ── DB selection ─────────────────────────────────────────────────────────────
case "$DB_TYPE" in
    sqlite|sqlite3|local)
        : "${DB_PATH:=$FLOWGATE_STORAGE_DIR/flowgate.db}"
        export DB_PATH
        echo "[entrypoint] DB_TYPE=$DB_TYPE  (file: $DB_PATH)"
        ;;
    mysql|postgres)
        : "${DB_HOST:=db}"
        if [ "$DB_TYPE" = "postgres" ]; then
            : "${DB_PORT:=5432}"
            : "${DB_SCHEMA:=public}"   # postgres default schema (matches setup.sh)
            export DB_SCHEMA
        else
            : "${DB_PORT:=3306}"
        fi
        export DB_HOST DB_PORT
        echo "[entrypoint] DB_TYPE=$DB_TYPE  waiting for $DB_HOST:$DB_PORT ..."
        i=0
        while [ "$i" -lt 60 ]; do
            if python -c "import socket; s=socket.socket(); s.settimeout(2); s.connect(('$DB_HOST', int('$DB_PORT'))); s.close()" 2>/dev/null; then
                echo "[entrypoint] $DB_TYPE is reachable."
                break
            fi
            i=$((i + 1)); sleep 2
        done
        [ "$i" -ge 60 ] && echo "[entrypoint] WARNING: $DB_HOST:$DB_PORT not reachable after 120s — starting anyway."
        ;;
    *)
        echo "[entrypoint] WARNING: unrecognized DB_TYPE='$DB_TYPE' — letting the server validate it."
        ;;
esac

# Agent Registry pepper (0078 T0004) — HMAC key for every Agent enrollment token
# and credential (flowgate/ai/agents/registry.py). No install path
# created it, so token issue answered 503 on every fresh container. Like the keys
# above it is generated once and persisted to the data volume, so restarts and
# container re-creation keep the same value. It is generated AFTER the DB wait on
# purpose: check_agent_pepper.py refuses (exit != 0) when Agent credentials already
# exist — they were issued under an original pepper that has been lost, and a new
# value would never authenticate them — or when the DB cannot be inspected yet.
# Then nothing is generated and the original must be restored by hand.
if [ -z "${FLOWGATE_AGENT_PEPPER:-}" ]; then
    if python "${FLOWGATE_SERVER_DIR:-/app/server}/check_agent_pepper.py" --quiet; then
        FLOWGATE_AGENT_PEPPER="$(gen)"
        export FLOWGATE_AGENT_PEPPER
        persist FLOWGATE_AGENT_PEPPER "$FLOWGATE_AGENT_PEPPER"
        chmod 600 "$SECRETS_FILE" 2>/dev/null || true
        echo "[entrypoint] generated a new Agent pepper (persisted to the data volume)"
    else
        echo "[entrypoint] WARNING: FLOWGATE_AGENT_PEPPER not generated (reason above). Agent token"
        echo "[entrypoint]   issue / enrollment / heartbeat answer 503 until it is set in $SECRETS_FILE"
        echo "[entrypoint]   or the container environment, and the container restarts."
    fi
fi

# ── Optional admin bootstrap (idempotent; every engine) ──────────────────────
# 0273 NR0003 P1-1: this was SQLite-only because create_dev_user.py opened the DB
# with `import sqlite3`, so a mysql/postgres container came up with no account
# that could log in. The script is engine-neutral now (server/db_bootstrap.py).
# Set FLOWGATE_ADMIN_USERNAME + FLOWGATE_ADMIN_PASSWORD to auto-seed the first
# account; re-runs skip if it already exists.
if [ -n "${FLOWGATE_ADMIN_USERNAME:-}" ] && [ -n "${FLOWGATE_ADMIN_PASSWORD:-}" ]; then
    echo "[entrypoint] ensuring admin account '$FLOWGATE_ADMIN_USERNAME' ..."
    # Importing config prepares the database, or says why it cannot and ends with the server's exit code.
    _rc=0
    ( cd "${FLOWGATE_SERVER_DIR:-/app/server}" && python -c "import config" ) || _rc=$?
    if [ "$_rc" -ne 0 ]; then
        echo "[entrypoint] the database is not ready (reason above); no account created, server not started (exit $_rc)"
        exit "$_rc"
    fi
    ( cd "${FLOWGATE_SERVER_DIR:-/app/server}" && python create_dev_user.py \
        --username "$FLOWGATE_ADMIN_USERNAME" \
        --email "${FLOWGATE_ADMIN_EMAIL:-${FLOWGATE_ADMIN_USERNAME}@flowgate.local}" \
        --password "$FLOWGATE_ADMIN_PASSWORD" --admin ) \
        || echo "[entrypoint] admin seed skipped/failed (continuing)"
fi

echo "[entrypoint] starting: $*"
exec "$@"
