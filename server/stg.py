import os
import sys
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# FLOWGATE_STORAGE_DIR is provided by server/.env (no hardcoded host path).
load_dotenv(os.path.join(BASE_DIR, ".env"))

# Values saved on the System > Server start settings screen win over .env and the service
# definition (see startup_env).
sys.path.insert(0, BASE_DIR)
import startup_env  # noqa: E402

startup_env.apply()

# Resolve static/ relative paths relative to server/
os.chdir(BASE_DIR)
sys.path.insert(0, BASE_DIR)

def _listen_port() -> int:
    """Port from FLOWGATE_PORT, falling back to 8089.

    this was hardcoded, and deploy/flowgate.service runs this
    file — so a Linux box with 8089 already taken could not be installed without
    editing the source, while setup.ps1 has had a -Port parameter all along.
    A blank or non-numeric value falls back rather than crashing the service.
    """
    raw = (os.environ.get("FLOWGATE_PORT") or "").strip()
    if not raw:
        return 8089
    try:
        return int(raw)
    except ValueError:
        print(f"[stg] ignoring invalid FLOWGATE_PORT={raw!r}; using 8089", file=sys.stderr)
        return 8089


def _env_flag(name: str, default: bool) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"[stg] ignoring invalid {name}={raw!r}; using {default}", file=sys.stderr)
        return default


def _run_again() -> None:
    """Start this file again with the same interpreter and arguments; does not return.

    A fresh process, not uvicorn.run() in this one: .env and the start settings the wizard
    just wrote (port, bind address, storage) are read at the top of this file.
    """
    argv = [sys.executable, os.path.join(BASE_DIR, os.path.basename(__file__)), *sys.argv[1:]]
    print("[stg] install finished; starting FlowGate", flush=True)
    sys.stderr.flush()
    if os.name != "nt":
        os.execv(sys.executable, argv)      # same PID: systemd and pid files keep tracking it
    # Windows has no in-place exec (os.execv returns control to the console at once), so run
    # the main app as a child and stay until it ends; Ctrl+C reaches the child as well.
    import subprocess

    child = subprocess.Popen(argv)
    while True:
        try:
            sys.exit(child.wait())
        except KeyboardInterrupt:
            continue


if __name__ == "__main__":
    import worker_guard

    reload = _env_flag("FLOWGATE_RELOAD", False)
    workers = _env_int("FLOWGATE_WORKERS", 1)
    if not reload:      # uvicorn ignores workers under reload
        worker_guard.require_single(workers, "FLOWGATE_WORKERS")

    import uvicorn
    import install_app

    if not install_app.install_locked():
        # FR-1: no .env or no INSTALL_LOCK=true -> install app (config cannot be imported yet).
        if install_app.serve((os.environ.get("FLOWGATE_BIND_HOST") or "0.0.0.0").strip(), _listen_port()):
            # The wizard finished: start this file again so the main app comes up by itself,
            # with or without a service manager (run.sh, run.bat, `python stg.py`).
            _run_again()
        sys.exit(0)
    # reload=True ran the dev file-watcher in
    # production — deploy/flowgate.service runs this file. Reload is now opt-in
    # (FLOWGATE_RELOAD=true for dev; import-string form kept so it still works)
    # and FLOWGATE_WORKERS above 1 is refused above: the SSE publisher is
    # in-process, so events from one worker never reach subscribers on another.
    # timeout_graceful_shutdown: backstop so any stuck in-flight request (e.g. a
    # long-lived SSE stream) cannot block shutdown indefinitely.
    uvicorn.run(
        "routers.main:app",
        host=(os.environ.get("FLOWGATE_BIND_HOST") or "0.0.0.0").strip(),
        port=_listen_port(),
        reload=reload,
        workers=max(1, workers),
        timeout_graceful_shutdown=3,
    )