"""What the System > AI run and System > Connection and logs screens read and save.

``describe`` answers each value as it applies right now (asked from the code that uses it,
so the screen cannot drift from the behaviour), its default and its range on this server.
``save`` stores values in ``system_settings``; they apply without a restart.
"""
from __future__ import annotations

from contextlib import nullcontext

from flowgate.account.settings.repository import system_settings as _db
from flowgate.account.settings.system import runtime_values as _values
from flowgate.account.settings.system.runtime_values import InvalidValue  # noqa: F401 -- re-exported
from flowgate.infra.db import connection as _connection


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
        "operator_api_base": _saved_text_or("operator_api_base", "FLOWGATE_OPERATOR_API_BASE"),
        "query_log": request_scope_middleware._query_log_enabled(),
        "request_cache": request_cache.enabled(),
    }


def _bounds(key: str, host_limit: int) -> tuple[int | None, int | None]:
    """The range the screen accepts on this server (narrower than the key's own range where a
    value depends on the processor count or on another value)."""
    spec = _values.SPECS[key]
    if key == "selfcheck_host_limit":
        return spec.low, _processors()
    if key == "selfcheck_serial_reserve":
        return spec.low, max(0, host_limit - 1)
    if key == "retry_max_delay_sec":
        from flowgate.delivery.gate.jobs import store
        return max(spec.low, int(store.retry_base_sec())), spec.high
    return spec.low, spec.high


def describe() -> dict:
    effective = _effective()
    host_limit = int(effective["selfcheck_host_limit"])
    items = []
    for key, spec in _values.SPECS.items():
        low, high = _bounds(key, host_limit)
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
    locked, and the names that fetch and run a package once unblocked."""
    from flowgate.delivery.report.self_check import policy
    return {
        "groups": [{"id": group, "locked": group in policy.LOCKED_GROUPS, "names": list(names)}
                   for group, names in policy.DENY_GROUPS.items()],
        "fetch_and_run": list(policy.FETCH_AND_RUN),
    }


def save(updates: dict[str, object], updated_by: str | None = None) -> None:
    """Store every value or none. ``None`` removes the saved value."""
    unknown = sorted(set(updates) - set(_values.SPECS))
    if unknown:
        raise InvalidValue(unknown[0], "unknown_key")
    host_limit = None
    if updates.get("selfcheck_host_limit") is not None:
        low, high = _bounds("selfcheck_host_limit", 0)
        host_limit = int(_values.canonical("selfcheck_host_limit", updates["selfcheck_host_limit"], low, high))
    if host_limit is None:
        from flowgate.delivery.report.self_check import policy
        host_limit = policy.host_capacity()[0]
    rows: dict[str, str | None] = {}
    for key, value in updates.items():
        if value is None:
            rows[key] = None
            continue
        low, high = _bounds(key, host_limit)
        rows[key] = _values.canonical(key, value, low, high)
    transaction = getattr(_connection.get_store(), "transaction", None)
    with transaction() if transaction is not None else nullcontext():
        for key, text in rows.items():
            if text is None:
                _db.delete(key)
            else:
                _db.set_value(key, text, _values.value_type(key), updated_by=updated_by)
    _values.invalidate()
