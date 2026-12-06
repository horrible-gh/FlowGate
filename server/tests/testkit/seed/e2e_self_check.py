"""The Self-check scenario world: ``git_world`` plus a report (TR) and a TR(new) draft owner token.

    from testkit.seed import e2e_self_check
    world = e2e_self_check.report_world(git_world)   # adds "tr" and "draft_token"

Built before the server process starts (needs ``store``); the scenario then reaches everything through HTTP. The command
a run executes is the ``fake_check`` double (``testkit.fakes.e2e_self_check``), not a file of the Flow.
"""
from __future__ import annotations


def report_world(world: dict) -> dict:
    """``world`` with a report of its Flow (``tr``) and the raw bearer of a TR(new) worker of that Flow (``draft_token``)."""
    from testkit.seed import delivery_report

    return {**world,
            "tr": delivery_report.create_tr(world["flow"], world["admin"]),
            "draft_token": delivery_report.draft_owner(world["flow"], world["admin"])["raw_token"]}
