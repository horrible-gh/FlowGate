#!/usr/bin/env bash
#
# FlowGate setup (Linux). Asks nothing by default:
#   venv + dependencies → client and help site build → service → start → print the install URL.
# Settings (DB, admin, keys) are then made in the browser (server/install_app.py).
#
#   ./setup.sh             install, then finish setup in the browser
#   ./setup.sh --no-sudo   skip sudo; register a `systemctl --user` service
#   ./setup.sh --cli       old terminal flow: prompts for DB, CORS origin, admin, AI
#
# Service: with sudo → /etc/systemd/system/flowgate.service (runs as this user).
# The default run only uses sudo when it needs no password (sudo -n).
# Otherwise → ~/.config/systemd/user/flowgate.service (+ loginctl enable-linger).
# If that cannot start either → background process via the generated ./run.sh,
# which is also the restart command. Result: server/.service_mode
# (kind=system|user|none, linger=yes|no).
#
# Unattended (CI): preset values write server/.env with INSTALL_LOCK=true, create
# the admin and skip the install screen:
#
#   DB_TYPE=postgres DB_HOST=127.0.0.1 DB_PORT=5432 \
#   DB_USER=flowgate DB_PASSWORD=secret DB_DATABASE=flowgate \
#   FLOWGATE_ADMIN_USERNAME=admin FLOWGATE_ADMIN_PASSWORD=secret ./setup.sh
#
# Other settings honoured in that mode:
#   FLOWGATE_PORT          listen port          (default 8089)
#   FLOWGATE_BIND_HOST     listen address       (default 0.0.0.0)
#   ALLOWED_ORIGIN         CORS origin          (default '' — blocks all cross-origin)
#   FLOWGATE_ADMIN_EMAIL   first admin's email  (default <username>@flowgate.local)
#   FLOWGATE_AI_KIND       first AI provider    (claude|copilot|codex — setting any
#                          FLOWGATE_AI_* seeds it; the full list is in ./setup-ai.sh --help)
#
# The server prepares the database on first boot (sqlite | mysql | postgres),
# so no manual schema step is needed.
#
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
STORAGE_DIR="$ROOT/storage"
ENV_FILE="$ROOT/server/.env"
SERVICE_FILE="$ROOT/deploy/flowgate.service"
TERMINAL_SERVICE_FILE="$ROOT/deploy/flowgate-terminal.service"
RENDERED_SERVICE="$ROOT/deploy/flowgate.rendered.service"
MODE_FILE="$ROOT/server/.service_mode"
RUN_USER="$(id -un)"
RUN_GROUP="$(id -gn)"

CLI=0
NO_SUDO=0
for arg in "$@"; do
    case "$arg" in
        --cli) CLI=1 ;;
        --no-sudo) NO_SUDO=1 ;;
        *) echo "[!] Unknown option '$arg' (use --cli, --no-sudo)"; exit 1 ;;
    esac
done

# Prompts only with --cli and a terminal on stdin.
INTERACTIVE=0
[[ $CLI -eq 1 && -t 0 ]] && INTERACTIVE=1

# CONFIGURE=1 writes server/.env here (--cli or preset values); otherwise the
# browser install screen does it.
CONFIGURE=$CLI
if [[ -n "${DB_TYPE:-}${FLOWGATE_ADMIN_USERNAME:-}${FLOWGATE_ADMIN_PASSWORD:-}" ]]; then
    CONFIGURE=1
fi

if [[ $CONFIGURE -eq 1 ]]; then
    # DB selection. 0273 NR0003 §5-1: asked (with --cli), defaulting to sqlite3.
    DB_TYPE="${DB_TYPE:-}"
    if [[ -z "$DB_TYPE" && $INTERACTIVE -eq 1 ]]; then
        echo "Which database should FlowGate use?"
        echo "  sqlite3   file-backed, no external server (default)"
        echo "  mysql     MySQL / MariaDB"
        echo "  postgres  PostgreSQL"
        read -rp "DB type [sqlite3]: " DB_TYPE
    fi
    DB_TYPE="${DB_TYPE:-sqlite3}"
    case "$DB_TYPE" in
        sqlite|sqlite3|local|mysql|postgres) ;;
        *) echo "[!] Unsupported DB_TYPE='$DB_TYPE' (use sqlite3|mysql|postgres)"; exit 1 ;;
    esac

    # Listen port (0273 NR0003 P1-2) — read by server/stg.py, which the service runs.
    FLOWGATE_PORT="${FLOWGATE_PORT:-8089}"
    if ! [[ "$FLOWGATE_PORT" =~ ^[0-9]+$ ]] || (( FLOWGATE_PORT < 1 || FLOWGATE_PORT > 65535 )); then
        echo "[!] Invalid FLOWGATE_PORT='$FLOWGATE_PORT' (expected 1-65535)"; exit 1
    fi
    FLOWGATE_BIND_HOST="${FLOWGATE_BIND_HOST:-0.0.0.0}"
fi

# Set or replace KEY=VALUE in server/.env (| used as sed delimiter for paths).
set_env() {
    local key="$1" val="$2"
    if grep -q "^${key}=" "$ENV_FILE"; then
        sed -i "s|^${key}=.*|${key}=${val}|" "$ENV_FILE"
    else
        printf '%s=%s\n' "$key" "$val" >> "$ENV_FILE"
    fi
}

# True when the key is missing or set to an empty value.
env_unset() { ! grep -q "^${1}=.\+" "$ENV_FILE"; }

# Value of KEY in server/.env ('' when absent).
env_get() { [[ -f "$ENV_FILE" ]] && grep "^${1}=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- || true; }

installed() { [[ "$(env_get INSTALL_LOCK)" == true ]]; }

# base64-encoded 32-byte key, the form the AES-GCM helpers expect.
gen_b64_key() { python3 -c 'import os,base64; print(base64.b64encode(os.urandom(32)).decode())'; }

# ── service ──────────────────────────────────────────────────────────────────
SERVICE_KIND=none
LINGER=no
PID_FILE="$ROOT/logs/flowgate.pid"
OUT_LOG="$ROOT/logs/flowgate.out"
RUN_SH="$ROOT/run.sh"

# The default run never asks for a password (sudo -n); --cli / preset values on a
# terminal may, as before.
SUDO_ASK=0
[[ $CONFIGURE -eq 1 && -t 0 ]] && SUDO_ASK=1
SUDO=(sudo -n)
[[ $SUDO_ASK -eq 1 ]] && SUDO=(sudo)

have_systemd() { command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; }

can_sudo() {
    [[ $NO_SUDO -eq 0 ]] && command -v sudo >/dev/null 2>&1 || return 1
    sudo -n true 2>/dev/null && return 0
    [[ $SUDO_ASK -eq 1 ]] && sudo -v
}

render_unit() {  # <unit file>
    sed -e "s|__ROOT__|$ROOT|g" \
        -e "s|__USER__|$RUN_USER|g" \
        -e "s|__GROUP__|$RUN_GROUP|g" \
        -e "s|__STORAGE__|$STORAGE_DIR|g" \
        "$1" > "$RENDERED_SERVICE"
}

# User unit = system unit without User=/Group=, wanted by default.target.
render_user_unit() {  # <unit file>
    render_unit "$1"
    sed -i -e '/^User=/d' -e '/^Group=/d' \
        -e 's|^WantedBy=multi-user.target|WantedBy=default.target|' "$RENDERED_SERVICE"
}

# The unit of the terminal holder. `enable --now` starts it when it does not run and leaves a
# running one alone: a restart would end the open shells. It is installed before the server's unit:
# where it is missing, the server starts a holder of its own, which ends with the server's service.
install_system_terminal() {
    render_unit "$TERMINAL_SERVICE_FILE" \
        && "${SUDO[@]}" cp "$RENDERED_SERVICE" /etc/systemd/system/flowgate-terminal.service \
        && "${SUDO[@]}" systemctl daemon-reload \
        && "${SUDO[@]}" systemctl enable --now flowgate-terminal
}

install_user_terminal() {
    render_user_unit "$TERMINAL_SERVICE_FILE" \
        && cp "$RENDERED_SERVICE" "$HOME/.config/systemd/user/flowgate-terminal.service" \
        && systemctl --user daemon-reload \
        && systemctl --user enable --now flowgate-terminal
}

install_system_service() {
    install_system_terminal || true
    render_unit "$SERVICE_FILE"
    "${SUDO[@]}" cp "$RENDERED_SERVICE" /etc/systemd/system/flowgate.service || return 1
    if "${SUDO[@]}" systemctl daemon-reload && "${SUDO[@]}" systemctl enable flowgate \
        && "${SUDO[@]}" systemctl restart flowgate; then
        return 0
    fi
    "${SUDO[@]}" systemctl disable --now flowgate >/dev/null 2>&1 || true
    "${SUDO[@]}" systemctl disable --now flowgate-terminal >/dev/null 2>&1 || true
    return 1
}

install_user_service() {
    systemctl --user show-environment >/dev/null 2>&1 || return 1
    echo "==> systemd: user service (systemctl --user)"
    local linger=no
    if [[ "$(loginctl show-user "$RUN_USER" -p Linger --value 2>/dev/null)" == yes ]] \
        || loginctl --no-ask-password enable-linger "$RUN_USER" 2>/dev/null; then
        linger=yes
    fi
    mkdir -p "$HOME/.config/systemd/user" || return 1
    install_user_terminal || true
    render_user_unit "$SERVICE_FILE"
    cp "$RENDERED_SERVICE" "$HOME/.config/systemd/user/flowgate.service" || return 1
    if ! { systemctl --user daemon-reload && systemctl --user enable flowgate \
        && systemctl --user restart flowgate; }; then
        systemctl --user disable --now flowgate >/dev/null 2>&1 || true
        systemctl --user disable --now flowgate-terminal >/dev/null 2>&1 || true
        return 1
    fi
    LINGER=$linger
    if [[ $linger == no ]]; then
        echo "[!] Linger is off: the service stops at logout and does not start at boot."
        echo "    Ask an administrator to run:  sudo loginctl enable-linger $RUN_USER"
    fi
    if [[ -f /etc/systemd/system/flowgate.service ]]; then
        echo "[!] /etc/systemd/system/flowgate.service also exists — stop it if the port is taken."
    fi
}

# ./run.sh: (re)start without a service manager. It stops the server it started
# before (the PID file holds the python PID), passes only the storage dir like the
# unit does (so server/.env decides the port), and masks install tokens in the log.
write_run_sh() {
    {
        echo '#!/usr/bin/env bash'
        echo '# Generated by setup.sh: (re)starts FlowGate in the background (no systemd service).'
        printf 'ROOT=%q\nSTORAGE=%q\n' "$ROOT" "$STORAGE_DIR"
        cat <<'RUN'
PID_FILE="$ROOT/logs/flowgate.pid"
OUT_LOG="$ROOT/logs/flowgate.out"
mkdir -p "$ROOT/logs"
# Rebuild the client like the unit's ExecStartPre; a failed build keeps the previous dist.
bash -lc "'$ROOT/client_gui/build.sh'" >> "$OUT_LOG" 2>&1 \
    || echo "[!] Client build failed (see $OUT_LOG); starting anyway."
bash -lc "bash '$ROOT/manual/build.sh'" >> "$OUT_LOG" 2>&1 \
    || echo "[!] Help site build failed (see $OUT_LOG); starting anyway."
if [[ -f "$PID_FILE" ]]; then
    pid="$(cat "$PID_FILE")"
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null && grep -q stg.py "/proc/$pid/cmdline" 2>/dev/null; then
        kill "$pid"
        for _ in $(seq 20); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
        kill -0 "$pid" 2>/dev/null && kill -9 "$pid"
    fi
    rm -f "$PID_FILE"
fi
cd "$ROOT/server" || exit 1
env -i HOME="$HOME" USER="${USER:-$(id -un)}" LOGNAME="${LOGNAME:-$(id -un)}" PATH="$PATH" \
    ${LANG:+"LANG=$LANG"} FLOWGATE_STORAGE_DIR="$STORAGE" PYTHONUNBUFFERED=1 \
    nohup bash -lc "exec '$ROOT/.venv/bin/python' '$ROOT/server/stg.py'" < /dev/null \
    > >(nohup sed -u 's/token=[A-Za-z0-9_-]\{1,\}/token=<hidden>/g' >> "$OUT_LOG" 2>&1) 2>&1 &
echo $! > "$PID_FILE"
RUN
    } > "$RUN_SH"
    chmod +x "$RUN_SH"
}

install_service() {
    if have_systemd && can_sudo; then
        echo "==> systemd: system service (sudo)"
        if install_system_service; then
            SERVICE_KIND=system
        else
            echo "[!] The system service could not be installed — trying a user service."
        fi
    fi
    if [[ $SERVICE_KIND == none ]] && have_systemd; then
        if install_user_service; then
            SERVICE_KIND=user
        else
            echo "[!] No usable user service (systemctl --user)."
        fi
    fi
    if [[ $SERVICE_KIND == none ]]; then
        echo "==> Starting in the background (./run.sh)"
        write_run_sh
        "$RUN_SH"
        echo "[!] No auto-restart. After saving settings, restart by hand:"
        echo "    $(restart_cmd)"
    fi
    printf 'kind=%s\nlinger=%s\n' "$SERVICE_KIND" "$LINGER" > "$MODE_FILE"
}

logs_cmd() {
    case "$SERVICE_KIND" in
        system) echo "journalctl -u flowgate -n 50 --no-pager" ;;
        user)   echo "journalctl --user -u flowgate -n 50 --no-pager" ;;
        *)      echo "tail -n 50 $OUT_LOG" ;;
    esac
}

restart_cmd() {
    case "$SERVICE_KIND" in
        system) echo "sudo systemctl restart flowgate" ;;
        user)   echo "systemctl --user restart flowgate" ;;
        *)      echo "$RUN_SH" ;;
    esac
}

# A key's value in an env file ('' when absent; surrounding quotes dropped).
file_get() {
    local v
    v="$( [[ -f "$1" ]] && grep "^${2}=" "$1" | tail -n 1 | cut -d= -f2- || true)"
    v="${v%\"}"; v="${v#\"}"; v="${v%\'}"; v="${v#\'}"
    printf '%s' "$v"
}

# What server/stg.py will use: server/.env.startup (startup_env) wins over server/.env.
# The service passes neither key, so the caller's environment does not count.
server_setting() {
    if [[ -f "$ROOT/server/.env.startup" ]] && grep -q "^${1}=" "$ROOT/server/.env.startup"; then
        file_get "$ROOT/server/.env.startup" "$1"
    else
        file_get "$ENV_FILE" "$1"
    fi
}

listen_port() {
    local p
    p="$(server_setting FLOWGATE_PORT)"
    [[ "$p" =~ ^[0-9]+$ ]] || p=8089
    echo "$p"
}

# Host part of a printed URL.
url_host() {
    local h="${1:-0.0.0.0}"
    if [[ "$h" == 0.0.0.0 || "$h" == "::" || -z "$h" ]]; then
        h="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
    fi
    echo "${h:-localhost}"
}

echo "==> Server: venv + dependencies"
# venv lives outside server/ so uvicorn's reload watcher (which watches the
# server/ tree) doesn't crawl thousands of venv files. Remove any stale inner
# venv left by an earlier setup.
rm -rf "$ROOT/server/.venv"
python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/pip" install --upgrade pip
"$ROOT/.venv/bin/pip" install -r "$ROOT/server/requirements.txt"
mkdir -p "$STORAGE_DIR"

echo "==> Client: build → client_gui/dist"
# flowgate.v02gui.0024: client_gui is the only client, so a preset install stops on a failed
# build. The install screen is a standalone page (D3), so the default run goes on.
BUILD_OK=1
bash "$ROOT/client_gui/build.sh" || BUILD_OK=0
if [[ $BUILD_OK -eq 0 ]]; then
    [[ $CONFIGURE -eq 1 ]] && { echo "[!] Client build failed."; exit 1; }
    echo "[!] Client build failed. The install screen still starts; fix the build before"
    echo "    finishing setup (the service rebuilds the client at every start)."
fi

echo "==> Help site: build → manual/dist"
bash "$ROOT/manual/build.sh" || echo "[!] Help site build failed; setup goes on without it."

if [[ $CONFIGURE -eq 0 ]]; then
    # The install app writes a fresh token at every start (F143-2): wait for one
    # newer than this marker. The unit rebuilds the client first, so allow time.
    MARK="$(mktemp)"
    trap 'rm -f "$MARK"' EXIT
    if [[ -n "${FLOWGATE_PORT:-}${FLOWGATE_BIND_HOST:-}" ]]; then
        echo "[i] FLOWGATE_PORT / FLOWGATE_BIND_HOST apply to preset installs only; set them in the install screen."
    fi
    install_service
    PORT="$(listen_port)"
    HOST="$(url_host "$(server_setting FLOWGATE_BIND_HOST)")"
    if installed; then
        echo "[i] Already installed: http://$HOST:$PORT/flowgate"
        exit 0
    fi
    TOKEN=""
    for _ in $(seq 180); do
        for f in "$STORAGE_DIR/.install_token" "$ROOT/server/.install_token"; do
            if [[ -s "$f" && "$f" -nt "$MARK" ]]; then TOKEN="$(head -n 1 "$f")"; break 2; fi
        done
        sleep 1
    done
    if [[ -z "$TOKEN" ]]; then
        echo "[!] The install screen did not start. Check:  $(logs_cmd)"
        exit 1
    fi
    echo "[i] Install: http://$HOST:$PORT/flowgate/install?token=$TOKEN"
    exit 0
fi

echo "==> Server: .env (DB_TYPE=$DB_TYPE)"
[[ -f "$ENV_FILE" ]] || cp "$ROOT/server/.env.sample" "$ENV_FILE"
set_env CONTEXT /flowgate
set_env DB_TYPE "$DB_TYPE"
case "$DB_TYPE" in
    sqlite|sqlite3|local)
        # File-backed DB — no external server needed.
        set_env DB_PATH "$STORAGE_DIR/flowgate.db"
        ;;
    mysql|postgres)
        # Networked DB — pull connection settings from the environment; with --cli,
        # prompt for anything left unset, otherwise use the default.
        prompt_default() { local var="$1" msg="$2" def="$3" cur
            cur="$(eval "printf '%s' \"\${$var:-}\"")"
            if [[ -z "$cur" && $INTERACTIVE -eq 1 ]]; then read -rp "$msg [$def]: " cur; fi
            printf '%s' "${cur:-$def}"
        }
        DB_HOST="$(prompt_default DB_HOST 'DB host' 127.0.0.1)"
        DB_PORT="$(prompt_default DB_PORT 'DB port' "$([[ $DB_TYPE == postgres ]] && echo 5432 || echo 3306)")"
        DB_USER="$(prompt_default DB_USER 'DB user' flowgate)"
        DB_DATABASE="$(prompt_default DB_DATABASE 'DB name' flowgate)"
        DB_SCHEMA="${DB_SCHEMA:-$([[ $DB_TYPE == postgres ]] && echo public || echo '')}"
        if [[ -z "${DB_PASSWORD:-}" && $INTERACTIVE -eq 1 ]]; then read -rsp 'DB password: ' DB_PASSWORD; echo; fi
        set_env DB_HOST "$DB_HOST"
        set_env DB_PORT "$DB_PORT"
        set_env DB_USER "$DB_USER"
        set_env DB_PASSWORD "${DB_PASSWORD:-}"
        set_env DB_DATABASE "$DB_DATABASE"
        set_env DB_SCHEMA "$DB_SCHEMA"
        ;;
esac
# FLOWGATE_STORAGE_DIR is NOT a Settings field — having it in .env triggers
# pydantic's extra_forbidden. Strip it; it's passed via the systemd unit instead.
sed -i '/^FLOWGATE_STORAGE_DIR=/d' "$ENV_FILE"
# Generate a SECRET_KEY only when empty — don't rotate it on re-runs.
if ! grep -q '^SECRET_KEY=.\+' "$ENV_FILE"; then
    set_env SECRET_KEY "$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
fi
# Token pepper (D020): generate v1 and point ACTIVE_ID at it, only when unset.
# Don't rotate on re-runs — existing token hashes depend on this value.
if ! grep -q '^FLOWGATE_TOKEN_PEPPER_v1=.\+' "$ENV_FILE"; then
    set_env FLOWGATE_TOKEN_PEPPER_v1 "$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
    set_env FLOWGATE_TOKEN_PEPPER_ACTIVE_ID v1
fi
# TOTP secret encryption key (0273 NR0003 P1-3). This existed in NO install path
# — not .env.sample, not either setup script, not the container entrypoint. The
# server still boots without it, so installs looked fine; the failure surfaced
# later, as a RuntimeError the first time a user enrolled in 2FA. Like the
# pepper, rotating it would orphan already-stored secrets, so generate once.
if env_unset FLOWGATE_TOTP_ENCRYPT_KEY; then
    set_env FLOWGATE_TOTP_ENCRYPT_KEY "$(gen_b64_key)"
fi
# Git credential encryption key (0273 NR0003 P2-2). The container entrypoint
# already generates this; host installs left it blank and fell back to a
# plaintext key file under the storage root. Same one-shot rule.
if env_unset FLOWGATE_GIT_ENCRYPT_KEY; then
    set_env FLOWGATE_GIT_ENCRYPT_KEY "$(gen_b64_key)"
fi
# AI provider API key encryption (0371 NR0007 §3). ai_providers.api_key is now
# stored encrypted; this is the key that reads it back. Generate once — rotating
# it orphans every stored provider key, so back it up together with the DB.
if env_unset FLOWGATE_AI_ENCRYPT_KEY; then
    set_env FLOWGATE_AI_ENCRYPT_KEY "$(gen_b64_key)"
fi
# Agent Registry pepper (0078 T0004). Every Agent enrollment token and credential
# is stored as an HMAC keyed by it; it existed in no install path, so token issue
# answered 503 on every fresh install. Generate once, never rotate — but only when
# no Agent is registered yet: a credential stored under a lost original pepper never
# matches a new one, so in that case the original has to be restored by hand.
if env_unset FLOWGATE_AGENT_PEPPER; then
    if "$ROOT/.venv/bin/python" "$ROOT/server/check_agent_pepper.py" --quiet; then
        set_env FLOWGATE_AGENT_PEPPER "$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
        echo "[i] Generated FLOWGATE_AGENT_PEPPER in $ENV_FILE (back it up; never change it)."
    else
        echo "[!] FLOWGATE_AGENT_PEPPER was NOT generated (reason above). Agent token issue,"
        echo "    enrollment and heartbeat answer 503 until it is set in $ENV_FILE and the service restarts."
    fi
fi

# Listen address — read by server/stg.py, which the systemd unit runs.
set_env FLOWGATE_PORT "$FLOWGATE_PORT"
set_env FLOWGATE_BIND_HOST "$FLOWGATE_BIND_HOST"

# CORS (0273 NR0003 P2-1, hardened 0371 NR0007 §2). A blank ALLOWED_ORIGIN now
# fails closed — no cross-origin browser request is allowed until an operator
# opts in. Ask for the real service URL; '*' stays available as an explicit choice.
if [[ -z "${ALLOWED_ORIGIN:-}" && $INTERACTIVE -eq 1 ]]; then
    echo
    echo "Service URL browsers will load FlowGate from (used as the CORS origin)."
    echo "Example: https://flowgate.example.com   — leave blank to block all cross-origin requests."
    read -rp "Service URL []: " ALLOWED_ORIGIN
fi
if [[ -n "${ALLOWED_ORIGIN:-}" ]]; then
    set_env ALLOWED_ORIGIN "$ALLOWED_ORIGIN"
else
    set_env ALLOWED_ORIGIN ''
    echo "[i] ALLOWED_ORIGIN is unset — cross-origin browser requests are blocked."
    echo "    The installed client is same-origin and unaffected. Set ALLOWED_ORIGIN in $ENV_FILE"
    echo "    to your service URL to allow a separately-hosted client, or to '*' to allow any origin."
fi

# Configured here, so server/stg.py starts the main app, not the install screen.
set_env INSTALL_LOCK true

install_service

echo "==> Admin account"
# 0273 NR0003 P1-1: this bootstrap now runs for EVERY engine. It used to be
# gated on sqlite because create_dev_user.py opened the DB with `import sqlite3`,
# which meant a completed DB_TYPE=postgres install had no account that could log
# in — the install finished, and the product was unusable. Both that script and
# check_db_ready.py are engine-neutral now (server/db_bootstrap.py).
#
# Wait for the server to finish preparing the DB, not merely for the DB to answer:
# flowgate.db exists as soon as the server connects, and the networked engines
# accept connections long before the DB holds the __SYSTEM__ project and role
# rows that create_dev_user.py needs (missing them => FK violation).
READY_ARGS=(--wait 300)
if [[ "$DB_TYPE" == sqlite || "$DB_TYPE" == sqlite3 || "$DB_TYPE" == local ]]; then
    READY_ARGS+=(--db "$STORAGE_DIR/flowgate.db")
fi
if "$ROOT/.venv/bin/python" "$ROOT/server/check_db_ready.py" "${READY_ARGS[@]}"; then
    # FLOWGATE_ADMIN_* let an unattended install seed the account without a TTY;
    # they mirror the names docker-compose.yml already uses for the same purpose.
    ADMIN_USER="${FLOWGATE_ADMIN_USERNAME:-}"
    ADMIN_PW="${FLOWGATE_ADMIN_PASSWORD:-}"
    if [[ -z "$ADMIN_USER" && $INTERACTIVE -eq 1 ]]; then
        read -rp "Admin username [admin]: " ADMIN_USER
    fi
    ADMIN_USER="${ADMIN_USER:-admin}"
    if [[ -z "$ADMIN_PW" && $INTERACTIVE -eq 1 ]]; then
        while [[ -z "$ADMIN_PW" ]]; do
            read -rsp "Admin password: " ADMIN_PW; echo
        done
    fi
    # The email was hardcoded to <username>@flowgate.local; make it overridable.
    ADMIN_EMAIL="${FLOWGATE_ADMIN_EMAIL:-${ADMIN_USER}@flowgate.local}"
    if [[ -z "$ADMIN_PW" ]]; then
        echo "[!] No admin password given (set FLOWGATE_ADMIN_PASSWORD for unattended installs)."
        echo "    Create the account later with:"
        echo "    $ROOT/.venv/bin/python server/create_dev_user.py --username admin --email admin@flowgate.local --password <pw> --admin"
    else
        # Skips automatically if the account already exists (re-run safe).
        "$ROOT/.venv/bin/python" "$ROOT/server/create_dev_user.py" \
            --username "$ADMIN_USER" \
            --email "$ADMIN_EMAIL" \
            --password "$ADMIN_PW" \
            --admin || true
    fi

    echo "==> AI provider"
    # ── AI provider (0292 T0003) ─────────────────────────────────────────────
    # An install used to finish with an EMPTY ai_providers table, so nothing
    # AI-driven worked until someone found the settings screen — and the omission
    # only showed up later as a run dying with "all_providers_failed".
    #
    # Deliberately just y/n here. Which provider, which command and which key are
    # all asked by seed_ai_provider.py, so the prompts exist once instead of once
    # per shell, and adding a provider kind never touches this file (CH0002).
    SEED_AI=0
    if [[ -n "${FLOWGATE_AI_KIND:-}${FLOWGATE_AI_EXEC_TYPE:-}${FLOWGATE_AI_CLI_COMMAND:-}" ]]; then
        # Preset for an unattended install — seed without asking, mirroring how
        # FLOWGATE_ADMIN_* skips the admin prompts above.
        SEED_AI=1
    elif [[ $INTERACTIVE -eq 1 ]]; then
        read -rp "Register an AI provider now? [y/N]: " ANSWER
        # `if` rather than `[[ ]] && SEED_AI=1`: under `set -e` the short-circuit
        # form exits the whole installer the moment the answer is not y.
        if [[ "$ANSWER" =~ ^[Yy] ]]; then SEED_AI=1; fi
    fi
    if [[ $SEED_AI -eq 1 ]]; then
        # Skips a provider that is already registered (re-run safe), and a failed
        # probe must not fail the install — the provider is stored either way.
        "$ROOT/.venv/bin/python" "$ROOT/server/seed_ai_provider.py" || true
    else
        echo "    Skipped. Register one whenever you like:"
        echo "    $ROOT/setup-ai.sh"
    fi
else
    echo "[!] DB migrations did not finish — create the admin account manually later:"
    echo "    $ROOT/.venv/bin/python server/create_dev_user.py --username admin --email admin@flowgate.local --password <pw> --admin"
    echo "    ...and register an AI provider with:"
    echo "    $ROOT/setup-ai.sh"
fi

echo
echo "──────────────────────────────────────────────────────────────"
case "$SERVICE_KIND" in
    system) sudo systemctl status flowgate --no-pager || true ;;
    user)   systemctl --user status flowgate --no-pager || true ;;
esac
cat <<EOF

Done. FlowGate should be running on port $FLOWGATE_PORT (service: $SERVICE_KIND).

  Open:     http://$(url_host "$FLOWGATE_BIND_HOST"):$FLOWGATE_PORT
  Logs:     $(logs_cmd)
  Restart:  $(restart_cmd)
  Rebuild client after FE changes:
            ./client_gui/build.sh    (then hard-refresh the browser; no restart needed)

Notes:
  - DB: $DB_TYPE (the server prepares the schema on first boot).
  - Server runs as user '$RUN_USER', listening on $FLOWGATE_BIND_HOST:$FLOWGATE_PORT.
  - CORS origin: $(grep '^ALLOWED_ORIGIN=' "$ENV_FILE" | cut -d= -f2-)
  - For outbound/external token links, rebuild with an absolute URL:
      ./client_gui/build.sh https://<public-host>/flowgate
──────────────────────────────────────────────────────────────
EOF
