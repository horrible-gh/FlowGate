"""AI run leases on a Flow and extra branches of the base checkout, for the flow/workflow lock tests.

    from testkit.seed import flow_workflow_locks
    lease = flow_workflow_locks.hold_flow(flow)          # an admitted AI run holds the Flow
    flow_workflow_locks.lease_of(flow)                   # the active lease, None once released
    flow_workflow_locks.add_branch(checkout, "side")     # a local branch a Flow may take as its work base

The lease is taken through the real lease repository; the run stays unknown to the engine unless the
``ai_runs`` fake adds it.
"""
from testkit.seed.flow_workflow import add_branch, hold_flow, lease_of

__all__ = ["add_branch", "hold_flow", "lease_of"]
