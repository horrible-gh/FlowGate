"""Fakes of the flow/workflow lock tests: live AI runs that hold a Flow and the row lock of a work base change.

    from testkit.fakes.flow_workflow_locks import ai_runs, work_base_row_lock  # in a conftest

``ai_runs.add(flow, run_id)`` registers a live run of the Flow in the invoke engine's run table and
``ai_runs.finish(run_id)`` ends it. ``work_base_row_lock`` makes the first work base change wait inside the row
lock until a second change asks for it (see ``RowLockContention``).
"""
from testkit.fakes.flow_workflow import RowLockContention, ai_runs, work_base_row_lock

__all__ = ["RowLockContention", "ai_runs", "work_base_row_lock"]
