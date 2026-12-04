"""L-1 §2.2: account selection and card execution availability; public views only."""
from flowgate.ai.roles.role_reads import ai_providers, workspace_service, isolated_read

ACCOUNT, CARD = "account", "card"


def lookup(provider_id):
    return ai_providers.get_public_row(provider_id)


def _personal_runnable(row):
    """a user's own AI assigned to a remote Agent runs on that Agent: a remote CLI, or
    (F130) a remote API whose model calls that Agent makes. (F130) A local API runs too: this
    server makes its calls, for its owner only and toward public addresses only. A local CLI
    does not (it would run a program on this server).
    The card's run start (admission.start_run, requester = the run starter) still refuses it
    unless the starter owns it, so a card never runs another user's AI nor swaps it for one."""
    exec_type = row.get("exec_type") or "cli"
    if exec_type == "api" and (row.get("exec_location") or "local") == "local":
        return True
    return (exec_type in ("cli", "api") and row.get("exec_location") == "remote"
            and bool(row.get("target_agent_id")))


def check_availability(provider_id, level, user_id=None, project_id=None):
    def check():
        row = lookup(provider_id)
        if row is None:
            return "deleted"
        if not row.get("enabled"):
            return "inactive"
        if level == ACCOUNT:
            return None if (row.get("owner_scope") == "system" or row.get("owner_user_id") == user_id) else "not_selectable"
        runnable_personal = row.get("owner_scope") != "system" and _personal_runnable(row)
        allowed = workspace_service.allowed_resource_ids(project_id, "provider")
        # The workspace allowlist governs shared AI; a runnable own AI is exempt (approved (A)).
        if allowed is not None and provider_id not in allowed and not runnable_personal:
            return "not_allowed_in_project"
        if row.get("owner_scope") != "system" and not runnable_personal:
            return "personal_not_runnable"
        return None
    try:
        return isolated_read(check, "fg_role_avail_read")
    except Exception:
        return "registry_unreadable"


# F138 v3 (시안 qek7riij v3 §2): the role assignment stage's cause of an unusable card AI (``check_availability``) as the
# refusal reason code the screens word -- the run result window's cause box and the AI 사용 불가 badge, the same codes
# as a start refusal (``ai_disabled`` ...). ``inactive`` splits by whose AI it is (a personal AI's owner or an admin
# turned it off). Any other cause has no reason code (None: shown as before).
ASSIGNMENT_REFUSAL_REASONS = {"deleted": "ai_deleted", "not_allowed_in_project": "ai_not_allowed",
                              "personal_not_runnable": "personal_not_runnable",
                              "registry_unreadable": "ai_check_unreadable"}


def assignment_refusal_reason(cause, provider_id=None, row=None):
    """The refusal reason code of the assignment cause ``cause`` (see ``ASSIGNMENT_REFUSAL_REASONS``); ``inactive``
    reads the AI's row (``row`` when the caller has it) -- a system AI is ``system_ai_disabled``, any other (or a row
    that cannot be read) ``ai_disabled``. Never raises."""
    if cause != "inactive":
        return ASSIGNMENT_REFUSAL_REASONS.get(cause)
    if row is None and isinstance(provider_id, str) and provider_id:
        try:
            row = isolated_read(lambda: lookup(provider_id), "fg_role_refusal_read")
        except Exception:
            row = None
    return "system_ai_disabled" if (row or {}).get("owner_scope") == "system" else "ai_disabled"


def selectable_ais(user_id):
    def read_rows():
        rows = list(ai_providers.list_scope(None))
        if user_id is not None:
            rows += list(ai_providers.list_user(user_id))
        return rows
    rows = isolated_read(read_rows, "fg_role_options_read")
    return [{"id": r["provider_id"], "name": r.get("name"), "exec_type": r.get("exec_type"),
             "kind": r.get("kind"), "owner_scope": r.get("owner_scope")}
            for r in rows if r.get("enabled")]


def display_name(provider_id, snapshot=None):
    try:
        row = isolated_read(lambda: lookup(provider_id), "fg_role_name_read")
        return row.get("name") if row and row.get("name") is not None else snapshot
    except Exception:
        return snapshot
