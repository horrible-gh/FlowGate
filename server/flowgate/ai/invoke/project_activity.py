"""F91-20: each Flow of one project with a locked Graph run or a live chat, for the mobile/tablet tree.

    {"ok": true, "flows": [{"group_id", "run_status": "running"|"paused"|"stopping"|null, "chat_running"}]}

No card data. A Flow with neither is left out; another project's Flow never appears. Reads only.
"""
from __future__ import annotations


def project_activity(project_id: str) -> dict:
    from flowgate.ai.invoke import service as ai_invoke_service  # noqa: PLC0415
    from flowgate.flow.graph.run.editing import LOCKED  # noqa: PLC0415
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415

    prefix = f"{project_id}."
    run_status: dict[str, str] = {}
    for run in run_store.project_active_runs(project_id) or []:
        group_id = str(run.get("active_group_id") or "")
        if group_id.startswith(prefix) and run.get("status") in LOCKED:
            run_status[group_id] = run["status"]
    chats: set[str] = set()
    for live in ai_invoke_service.list_live_runs(project_id=project_id) or []:
        group_id = str(live.get("group_id") or "")
        # same test as /active chat_runs
        if group_id.startswith(prefix) and str(live.get("doc_ref") or "").endswith("-CH"):
            chats.add(group_id)
    flows = [{"group_id": g, "run_status": run_status.get(g), "chat_running": g in chats}
             for g in sorted(set(run_status) | chats)]
    return {"ok": True, "flows": flows}
