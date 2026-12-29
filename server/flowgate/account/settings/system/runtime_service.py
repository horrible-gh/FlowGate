"""What the System > AI run, System > Connection and logs and System > Command execution screens
read and save.

``describe`` answers each value as it applies right now (asked from the code that uses it,
so the screen cannot drift from the behaviour), its default and its range on this server.
``save`` stores values in ``system_settings``; they apply without a restart.

``selfcheck_host_limit`` (the old "Self-check concurrency", a processor pool) is merged into the
Self-check command line: it reads as the pool the line's CPU x concurrency make, and a
saved value becomes the line's concurrency -- as many runs of the line's CPU as fill the pool.
"""
from __future__ import annotations

from contextlib import nullcontext

from flowgate.account.settings.repository import system_settings as _db
from flowgate.account.settings.system import help_site
from flowgate.account.settings.system import runtime_values as _values
from flowgate.account.settings.system.runtime_values import InvalidValue  # noqa: F401 -- re-exported
from flowgate.infra.db import connection as _connection

LEGACY_HOST_LIMIT = "selfcheck_host_limit"
_SC_CPU = "command_selfcheck_cpu"
_SC_CONCURRENCY = "command_selfcheck_concurrency"


def _processors() -> int:
    from flowgate.delivery.report.self_check import policy
    return len(policy.processor_ids()) or 1


def _config_text(name: str) -> str:
    try:
        from config import settings
        return str(getattr(settings, name, None) or "").strip().rstrip("/")
    except Exception:  # noqa: BLE001
        return ""


def _saved_text_or(key: str, config_name: str) -> str:
    saved = _values.stored_text(key)
    return saved if saved is not None else _config_text(config_name)


def _command_values() -> dict[str, object]:
    from flowgate.infra.process import command_limits
    values: dict[str, object] = {}
    for line in command_limits.LINES:
        current = command_limits.limits(line)
        values.update({command_limits.key(line, "cpu"): current.cpu,
                       command_limits.key(line, "ram_mb"): current.ram_mb,
                       command_limits.key(line, "concurrency"): current.concurrency})
    values[command_limits.BUDGET_KEY] = _values.stored_int(command_limits.BUDGET_KEY) or 0
    values[command_limits.WAIT_KEY] = command_limits.wait_limit_sec()
    return values


def _effective() -> dict[str, object]:
    from flowgate.ai.source import source_fingerprint
    from flowgate.app.http import request_scope_middleware
    from flowgate.delivery.gate.jobs import runner, store
    from flowgate.delivery.gate.publish import approval_freeze
    from flowgate.delivery.report.self_check import policy, queue
    from flowgate.infra.db import request_cache
    from flowgate.workspace.document.inbox import routes as inbox_routes
    from flowgate.workspace.question import report_policy_check

    cap, reserve = policy.host_capacity()
    return {
        "selfcheck_host_limit": cap,
        "selfcheck_serial_reserve": reserve,
        "selfcheck_queue_wait_sec": queue.wait_limit_sec(),
        "selfcheck_unblocked": ",".join(sorted(policy.unblocked())),
        **_command_values(),
        "job_workers_per_instance": runner.job_workers_per_instance(),
        "retry_max_attempts": store.retry_max_attempts(),
        "retry_max_delay_sec": int(store.retry_max_delay_sec()),
        "inbox_content_max_bytes": inbox_routes._content_max(),
        "inbox_dryrun_max": inbox_routes._dryrun_max(),
        "policy_reject_limit": report_policy_check.reject_limit(),
        "source_max_files": source_fingerprint.max_files(),
        "source_max_total_bytes": source_fingerprint.max_total_bytes(),
        "source_measure_seconds": source_fingerprint.measure_seconds(),
        "reconcile_auto_window_sec": runner.reconcile_auto_window_sec(),
        "pin_awaiting_cleanup_alert_sec": approval_freeze.pin_awaiting_cleanup_alert_sec(),
        "agent_api_base": _saved_text_or("agent_api_base", "FLOWGATE_AGENT_API_BASE"),
        "help_location": help_site.location(),
        "help_url": help_site.url(),
        "query_log": request_scope_middleware._query_log_enabled(),
        "request_cache": request_cache.enabled(),
    }


def _bounds(key: str, host_limit: int, processors: int | None = None) -> tuple[int | None, int | None]:
    """The range the screen accepts on this server (narrower than the key's own range where a
    value depends on the processor count or on another value)."""
    spec = _values.SPECS[key]
    if key == LEGACY_HOST_LIMIT or (key.startswith("command_") and key.endswith("_cpu")):
        return spec.low, processors if processors is not None else _processors()
    if key == "selfcheck_serial_reserve":
        return spec.low, max(0, host_limit - 1)
    if key == "retry_max_delay_sec":
        from flowgate.delivery.gate.jobs import store
        return max(spec.low, int(store.retry_base_sec())), spec.high
    return spec.low, spec.high


def describe(keys: tuple[str, ...] | None = None) -> dict:
    """Every value (or only ``keys``) with its default and range."""
    effective = _effective()
    host_limit = int(effective["selfcheck_host_limit"])
    processors = _processors()
    items = []
    for key, spec in _values.SPECS.items():
        if keys is not None and key not in keys:
            continue
        low, high = _bounds(key, host_limit, processors)
        item = {
            "key": key, "kind": spec.kind, "value": effective[key], "default": spec.default,
            "min": low, "max": high,
        }
        if key == "selfcheck_unblocked":
            item.update(_deny_list())
        items.append(item)
    return {"items": items}


def _deny_list() -> dict:
    """The Self-check deny list as the screen draws it: every group in order, which groups are
    locked, and the names that fetch and run a package once unblocked. Beside it, never inside it,
    ``execute_groups`` and ``execute_marks``: what a chat in execute mode does differently, from
    the chat's own rules. None of those names can be unblocked or saved here."""
    from flowgate.delivery.report.self_check import policy
    from flowgate.shared import ai_run_ports
    return {
        "groups": [{"id": group, "locked": group in policy.LOCKED_GROUPS, "names": list(names)}
                   for group, names in policy.DENY_GROUPS.items()],
        "fetch_and_run": list(policy.FETCH_AND_RUN),
        **ai_run_ports.chat_execute_mode_view(),
    }


def _int_after(updates: dict[str, object], key: str, current: int, processors: int) -> int:
    """The value ``key`` will have once ``updates`` are saved (validated), for ranges tied to it."""
    if key not in updates:
        return current
    if updates[key] is None:
        return int(_values.SPECS[key].default)
    low, high = _bounds(key, 0, processors)
    return int(_values.canonical(key, updates[key], low, high))


def save(updates: dict[str, object], updated_by: str | None = None) -> None:
    """Store every value or none. ``None`` removes the saved value."""
    from flowgate.infra.process import command_limits

    unknown = sorted(set(updates) - set(_values.SPECS))
    if unknown:
        raise InvalidValue(unknown[0], "unknown_key")
    processors = _processors()
    updates = dict(updates)
    rows: dict[str, str | None] = {}
    selfcheck = command_limits.limits(command_limits.SELFCHECK)
    cpu = _int_after(updates, _SC_CPU, selfcheck.cpu, processors)
    if LEGACY_HOST_LIMIT in updates:
        legacy = updates.pop(LEGACY_HOST_LIMIT)
        if legacy is None:
            updates.setdefault(_SC_CONCURRENCY, None)
        else:
            pool = int(_values.canonical(LEGACY_HOST_LIMIT, legacy, *_bounds(LEGACY_HOST_LIMIT, 0, processors)))
            updates.setdefault(_SC_CONCURRENCY, command_limits.legacy_concurrency(pool, cpu))
        rows[LEGACY_HOST_LIMIT] = None          # one place for the value from now on
    concurrency = _int_after(updates, _SC_CONCURRENCY, selfcheck.concurrency, processors)
    host_limit = command_limits.selfcheck_pool(cpu, concurrency, processors)
    for key, value in updates.items():
        if value is None:
            rows[key] = None
            continue
        low, high = _bounds(key, host_limit, processors)
        rows[key] = _values.canonical(key, value, low, high)
    transaction = getattr(_connection.get_store(), "transaction", None)
    with transaction() if transaction is not None else nullcontext():
        for key, text in rows.items():
            if text is None:
                _db.delete(key)
            else:
                _db.set_value(key, text, _values.value_type(key), updated_by=updated_by)
    _values.invalidate()


# ── System > Command execution ─────────────────────

COMMAND_SCREEN_KEYS = tuple(key for key in _values.SPECS if key.startswith("command_")) + (
    "selfcheck_serial_reserve", "selfcheck_queue_wait_sec", "selfcheck_unblocked")


def describe_command_limits() -> dict:
    """The command execution values grouped as the screen draws them: one row per line (CPU, RAM,
    concurrency, each with value / default / min / max), the RAM budget (saved value, 0 =
    automatic, and what applies), the AI/card wait limit and the Self-check queue values."""
    from flowgate.infra.process import command_limits, memory_limit

    by_key = {item["key"]: item for item in describe(COMMAND_SCREEN_KEYS)["items"]}
    budget, source = command_limits.budget_mb()
    return {
        "lines": [{"line": line, **{field: by_key[command_limits.key(line, field)]
                                    for field in command_limits.FIELDS}}
                  for line in command_limits.LINES],
        "budget": {**by_key[command_limits.BUDGET_KEY], "effective_mb": budget, "source": source,
                   "auto_mb": command_limits.budget_auto_mb()},
        "wait_sec": by_key[command_limits.WAIT_KEY],
        "selfcheck": {"serial_reserve": by_key["selfcheck_serial_reserve"],
                      "queue_wait_sec": by_key["selfcheck_queue_wait_sec"],
                      "unblocked": by_key["selfcheck_unblocked"]},
        "ram_limit": memory_limit.status(),
        "processors": _processors(),
    }


def save_command_limits(updates: dict[str, object], updated_by: str | None = None) -> None:
    """``save`` for the command execution screen's keys only."""
    outside = sorted(set(updates) - set(COMMAND_SCREEN_KEYS))
    if outside:
        raise InvalidValue(outside[0], "unknown_key")
    save(updates, updated_by=updated_by)
