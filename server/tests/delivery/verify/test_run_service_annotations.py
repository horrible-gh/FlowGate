"""The split remote TS run service: every function's annotations still resolve at runtime.

The service was split into several modules; the in-memory run handle ``_ActiveRun`` must be importable at runtime
from the module that defines the functions annotated with it, and ``service`` keeps exposing the same objects.
"""
import importlib
import inspect
import typing

from flowgate.delivery.verify.runs import run_state, run_steps
from flowgate.delivery.verify.runs import service as runs

SPLIT_MODULES = (
    "service", "run_state", "ts_parser", "tsr_report", "run_events", "test_gate", "spec_results", "run_view",
    "run_admission", "run_steps", "failure_origin",
)


def test_active_run_is_one_class_reachable_from_service():
    assert runs._ActiveRun is run_state._ActiveRun is run_steps._ActiveRun


def test_service_functions_annotated_with_active_run_resolve():
    assert typing.get_type_hints(runs._get_active_run)["return"] == typing.Optional[runs._ActiveRun]
    assert typing.get_type_hints(runs._execute_wait_step)["active"] == typing.Optional[runs._ActiveRun]
    assert typing.get_type_hints(runs._set_current_proc)["active"] is runs._ActiveRun
    assert typing.get_type_hints(runs._register_active_run)["return"] is runs._ActiveRun


def test_every_split_module_function_resolves_its_annotations():
    failures = []
    for name in SPLIT_MODULES:
        module = importlib.import_module(f"flowgate.delivery.verify.runs.{name}")
        for attr, value in vars(module).items():
            if inspect.isfunction(value) and value.__module__ == module.__name__:
                try:
                    typing.get_type_hints(value)
                except Exception as exc:  # noqa: BLE001 â collect every unresolved annotation
                    failures.append(f"{name}.{attr}: {type(exc).__name__}: {exc}")
    assert failures == []
