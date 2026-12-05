"""FlowGate-owned branch namespace: only FlowGate creates branches under ``fg/``."""

FG_BRANCH_PREFIX = "fg/"


def is_fg_branch(name: str) -> bool:
    return isinstance(name, str) and name.startswith(FG_BRANCH_PREFIX)
