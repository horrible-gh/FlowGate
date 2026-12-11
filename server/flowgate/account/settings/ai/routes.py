"""AI settings API router.

GET  /api/v1/system/ai-settings                       — global settings (+ catalog)
PUT  /api/v1/system/ai-settings                       — global full save
GET  /api/v1/projects/{project_id}/ai-settings        — project settings (+ effective)
PUT  /api/v1/projects/{project_id}/ai-settings        — project save (incl. mode switch)
GET  /api/v1/projects/{project_id}/ai-settings/effective — effective chain only
GET  /api/v1/system/ai-providers                      — system AI, read-only, any signed-in user
GET  /api/v1/me/ai-providers                          — the caller's own AI (rev7)
PUT  /api/v1/me/ai-providers                          — full save of the caller's own AI
PUT  /api/v1/me/ai-default                            — the caller's default AI (null = system default)
GET  /api/v1/me/ai-order                              — the caller's display order (system + own AI)
PUT  /api/v1/me/ai-order                              — save it (administrator: linked to the fallback order)

projects no longer own connection rows; a custom list save and the
project command probe answer 409 project_owned_ai_retired. the discussion  retired the project AI
policy as well: the project PUT accepts only "inherit" (409 project_ai_policy_retired otherwise).

api_key is write-only: requests may carry it (omit/null = keep, "" = delete,
value = replace); responses only ever carry api_key_set + api_key_hint.
Validation failures return 422 {code: "validation_failed", errors: [...]}.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Literal

from flowgate.ai.providers.repository.ai_providers import ProviderInUseError
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.rbac.decorators import require_permission
from flowgate.ai.providers import provider_probe as _probe
from flowgate.account.settings.ai import service as _svc
from flowgate.account.settings.system import first_run_checklist

router = APIRouter(tags=["AiSettings"])


class ProviderIn(BaseModel):
    id: str | None = None
    name: str = ""
    exec_type: str = ""
    kind: str = ""
    enabled: bool = True
    cli_command: str | None = None
    api_base_url: str | None = None
    api_model: str | None = None
    api_key: str | None = None
    project_access: str | None = None
    exec_location: str | None = None
    target_agent_id: str | None = None


class SystemAiSettingsPut(BaseModel):
    providers: list[ProviderIn] | None = None
    default_provider_id: str | None = None
    default_provider_index: int | None = None


class ProviderProbeIn(BaseModel):
    """Current editor form values for a connection test (0281 T0005 / NR0003 R1).

    Carries the live form — not a saved provider id — so the operator can test BEFORE
    saving, exactly as the Git settings test-connection does (GitSettingsView P0005 §3-2).
    """

    exec_type: str = "cli"
    kind: str = ""
    cli_command: str | None = None
    api_base_url: str | None = None
    # a remote CLI form is refused, never launched on this host.
    exec_location: str | None = None
    prompt: str | None = None
    # F130: an API row is tested from its saved settings (the key never travels in the form).
    provider_id: str | None = None


class CliPresetCommandIn(BaseModel):
    """Inputs for the canonical CLI command builder (flowgate.default.0519 T0007 §1).

    Read-only: this never touches a stored provider row. kind/model_name/skip_permissions
    map straight onto ai_settings_service.build_preset_command()'s own parameters.
    """

    kind: str = ""
    model_name: str | None = None
    skip_permissions: bool = False


class CliModelSelectionIn(BaseModel):
    kind: str
    version: str | None = None
    model: str | None = None
    effort: str | None = None
    executable: str | None = None
    timeout_seconds: int | None = Field(default=None, strict=True)


class CliPresetParseIn(BaseModel):
    cli_command: str = Field(max_length=_svc.CLI_COMMAND_MAX)
    kind: str | None = None


class ProjectAiSettingsPut(SystemAiSettingsPut):
    mode: str


class UserAiSettingsPut(BaseModel):
    providers: list[ProviderIn] | None = None


class PolicyMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=10000)


class PolicyAssistantPost(BaseModel):
    provider_id: str = Field(min_length=1, max_length=191)
    body: str = Field(default="", max_length=4000)
    messages: list[PolicyMessage] = Field(default_factory=list, max_length=100)
    locale: Literal["ko", "ja", "en"] = "ko"
    # flowgate.v02test.0057 F57-4: which section's policy the conversation drafts (qa = the question policy).
    section: Literal["qa", "report", "test"] = "qa"


@router.get("/me/question-policy/assistant/providers")
def policy_assistant_providers(user=Depends(get_current_user)):
    from flowgate.workspace.question import policy_assistant as assistant
    return {"providers": assistant.providers(user["user_id"])}


@router.post("/me/question-policy/assistant")
def start_policy_assistant(body: PolicyAssistantPost, user=Depends(get_current_user)):
    from flowgate.workspace.question import policy_assistant as assistant
    return assistant.start(user["user_id"], body.provider_id, body.body,
                           [m.model_dump() for m in body.messages], body.locale, section=body.section)


@router.get("/me/question-policy/assistant/{request_id}")
def policy_assistant_result(request_id: str, user=Depends(get_current_user)):
    from flowgate.workspace.question import policy_assistant as assistant
    return assistant.result(user["user_id"], request_id)


class QuestionPolicyPut(BaseModel):
    body: str


@router.get("/me/question-policy")
def get_question_policy(user=Depends(get_current_user)):
    from flowgate.workspace.question.repository import user_question_policies
    return {"ok": True, **user_question_policies.get(user["user_id"])}


@router.put("/me/question-policy")
def put_question_policy(body: QuestionPolicyPut, user=Depends(get_current_user)):
    from flowgate.workspace.question.repository import user_question_policies
    try:
        return {"ok": True, **user_question_policies.save(user["user_id"], body.body)}
    except ValueError as exc:
        raise HTTPException(422, detail={"code": str(exc)}) from exc


class PolicySectionPut(BaseModel):
    """flowgate.v02test.0057 F57-4: an omitted field keeps its saved value. ``enabled: null`` = the section default,
    ``provider_id: null`` = the policy AI follows the review AI setting."""

    body: str | None = Field(default=None, max_length=4000)
    enabled: bool | None = None
    provider_id: str | None = Field(default=None, max_length=191)


@router.get("/me/policy-sections")
def get_policy_sections(user=Depends(get_current_user)):
    """The caller's policy per section of the policy layer (qa, report, test), in display order."""
    from flowgate.workspace.question.repository import user_policy_sections as sections
    return {"ok": True, "sections": sections.get_all(user["user_id"]), "max_chars": sections.MAX_CHARS}


@router.put("/me/policy-sections/{section}")
def put_policy_section(section: Literal["qa", "report", "test"], body: PolicySectionPut,
                       user=Depends(get_current_user)):
    from flowgate.workspace.question.repository import user_policy_sections as sections
    fields = {name: getattr(body, name) for name in body.model_fields_set}
    if fields.get("body") is None:
        fields.pop("body", None)
    if fields.get("provider_id"):
        # Only an AI the caller may pick (system or their own) can run their policy check.
        if _svc.selectable_provider(None, fields["provider_id"], user["user_id"]) is None:
            raise HTTPException(409, detail={"code": "provider_unavailable"})
    try:
        return {"ok": True, **sections.save(user["user_id"], section, **fields)}
    except ValueError as exc:
        raise HTTPException(422, detail={"code": str(exc)}) from exc


class UserAiDefaultPut(BaseModel):
    """null = follow the system default."""

    provider_id: str | None = None


class DoctypeAssignmentIn(BaseModel):
    doc_type: str = ""
    provider_id: str = ""


class DoctypeProvidersPut(BaseModel):
    """Full-replace the project's "document type -> provider" assignment rules (0317 D0004).
    An empty list clears the map (back to the single default-provider behavior)."""

    assignments: list[DoctypeAssignmentIn] | None = None


def _providers_payload(body: SystemAiSettingsPut) -> list[dict] | None:
    if body.providers is None:
        return None
    # An omitted target keeps the saved assignment; explicit null requests removal.
    return [p.model_dump(exclude={"target_agent_id"})
            | ({"target_agent_id": p.target_agent_id}
               if "target_agent_id" in p.model_fields_set else {})
            for p in body.providers]


def _validation_error(exc: _svc.AiSettingsValidationError) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={"code": "validation_failed", "errors": exc.errors},
    )


def _conflict(exc: _svc.AiSettingsConflict) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": exc.code})


def _preset_command_payload(command: str | None) -> dict:
    """None means the kind has no preset (custom, or anything unrecognized) — answered
    as the same 422 validation_failed shape as an invalid model_name (T0007 §1)."""
    if command is None:
        raise _validation_error(
            _svc.AiSettingsValidationError([{"field": "kind", "reason": "unsupported_kind"}])
        )
    return {"ok": True, "cli_command": command}


@router.get("/system/ai-settings")
def get_system_ai_settings(
    user=Depends(require_permission("system.settings.manage")),
):
    return _svc.get_system_settings()


@router.put("/system/ai-settings")
def put_system_ai_settings(
    body: SystemAiSettingsPut,
    user=Depends(require_permission("system.settings.manage")),
):
    try:
        return _svc.save_system_settings(
            _providers_payload(body),
            body.default_provider_id,
            body.default_provider_index,
            updated_by=user.get("user_id"),
        )
    except ProviderInUseError as exc:
        raise HTTPException(status_code=409, detail={"code": "provider_in_use", "reason": exc.reason}) from exc
    except _svc.AiSettingsValidationError as exc:
        raise _validation_error(exc)


@router.get("/projects/{project_id}/ai-settings")
def get_project_ai_settings(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    try:
        return _svc.get_project_settings(project_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.put("/projects/{project_id}/ai-settings")
def put_project_ai_settings(
    project_id: str,
    body: ProjectAiSettingsPut,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        return _svc.save_project_settings(
            project_id,
            body.mode,
            _providers_payload(body),
            body.default_provider_id,
            body.default_provider_index,
            updated_by=user.get("user_id"),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except _svc.AiSettingsValidationError as exc:
        raise _validation_error(exc)
    except _svc.AiSettingsConflict as exc:
        raise _conflict(exc)


@router.get("/system/ai-providers")
def get_visible_system_ai(user=Depends(get_current_user)):
    """System AI as a read-only list for the AI 관리 screen (no commands or keys)."""
    return _svc.get_visible_system_ai()


@router.get("/me/ai-providers")
def get_my_ai_providers(user=Depends(get_current_user)):
    """The caller's own AI. There is no route that reads another user's list."""
    return _svc.get_user_settings(user["user_id"])


@router.put("/me/ai-providers")
def put_my_ai_providers(body: UserAiSettingsPut, user=Depends(get_current_user)):
    try:
        return _svc.save_user_settings(user["user_id"], _providers_payload(body))
    except ProviderInUseError as exc:
        raise HTTPException(status_code=409, detail={"code": "provider_in_use", "reason": exc.reason}) from exc
    except _svc.AiSettingsValidationError as exc:
        raise _validation_error(exc)


class MyProviderProbeIn(BaseModel):
    """F155: the row the screen showed; a saved connection that no longer matches is not run."""

    exec_type: str | None = None
    exec_location: str | None = None


@router.post("/me/ai-providers/{provider_id}/test-provider")
def test_my_ai_provider(
    provider_id: str,
    body: MyProviderProbeIn | None = None,
    user=Depends(get_current_user),
):
    """F130: 실행 확인 of one of the caller's own saved API connections (one baseline prompt with
    its stored key: a local API from this server toward a public address only, a remote API on
    its Agent). Another user's AI is never tried. Diagnostic only — never persists anything."""
    # F155: the body names the row the screen showed (exec_type / exec_location); if the saved
    # connection changed meanwhile, nothing is run (skipped / provider_changed).
    expected = body.model_dump(exclude_none=True) if body is not None else None
    return _probe.probe_user_api(user["user_id"], provider_id, expected)


@router.put("/me/ai-default")
def put_my_ai_default(body: UserAiDefaultPut, user=Depends(get_current_user)):
    try:
        return _svc.save_user_default(user["user_id"], body.provider_id)
    except _svc.AiSettingsValidationError as exc:
        raise _validation_error(exc)


class UserAiOrderPut(BaseModel):
    """Every AI of the AI 관리 list (system and own) in the caller's order."""

    order: list[str] | None = None


@router.get("/me/ai-order")
def get_my_ai_order(user=Depends(get_current_user)):
    """flowgate.v02test.0025: the caller's display order over system AI and their own AI."""
    return _svc.get_user_ai_order(user["user_id"], link_system_order=_manages_system_ai(user))


def _manages_system_ai(user: dict) -> bool:
    from flowgate.account.identity.rbac.decorators import _has_permission

    return _has_permission(user, "system.settings.manage", None)


@router.put("/me/ai-order")
def put_my_ai_order(body: UserAiOrderPut, user=Depends(get_current_user)):
    """Save the caller's display order. For an administrator (system.settings.manage) the system
    AI's relative order is linked: it is saved as the fallback order in the same transaction, and
    the answer says so (``system_order_changed``)."""
    try:
        return _svc.save_user_ai_order(
            user["user_id"], body.order, link_system_order=_manages_system_ai(user),
        )
    except _svc.AiSettingsValidationError as exc:
        raise _validation_error(exc)


@router.get("/ai-settings/cli-model-catalog")
def get_cli_model_catalog(user=Depends(get_current_user)):
    return {"ok": True, "catalog": _svc.get_cli_model_catalog()}


@router.post("/ai-settings/cli-preset-compose")
def compose_cli_preset(body: CliModelSelectionIn, user=Depends(get_current_user)):
    try:
        return {"ok": True, **_svc.compose_cli_preset(**body.model_dump())}
    except _svc.AiSettingsValidationError as exc:
        raise _validation_error(exc)


@router.post("/ai-settings/cli-preset-parse")
def parse_cli_preset(body: CliPresetParseIn, user=Depends(get_current_user)):
    selection = _svc.parse_cli_preset(body.cli_command, kind=body.kind)
    return {"ok": True, "kind": selection["kind"] if selection else "custom", "selection": selection}


@router.post("/me/ai-providers/cli-preset-command")
def build_my_cli_preset_command(body: CliPresetCommandIn, user=Depends(get_current_user)):
    try:
        command = _svc.build_preset_command(
            body.kind, body.model_name, skip_permissions=body.skip_permissions,
        )
    except _svc.AiSettingsValidationError as exc:
        raise _validation_error(exc)
    return _preset_command_payload(command)


@router.post("/system/ai-settings/test-provider")
def test_system_ai_provider(
    body: ProviderProbeIn,
    user=Depends(require_permission("system.settings.manage")),
):
    """Launch the form's cli_command on this host with a short timeout and report exit
    code + stderr tail (0281 T0005 R1). Diagnostic only — never persists anything."""
    result = _probe.probe_provider(body.model_dump())
    # F143-5: only a confirmed pass (ok) completes the first-run checklist's AI item; launched (timed out) does not;
    # login_required is remembered so the checklist can say so.
    first_run_checklist.record_ai_test(result, user.get("user_id"))
    return result


@router.post("/projects/{project_id}/ai-settings/test-provider")
def test_project_ai_provider(
    project_id: str,
    body: ProviderProbeIn,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    """Retired with project-owned AI: a project editor may no longer launch an arbitrary
    command on the server. System AI is probed from the system settings route."""
    raise _conflict(_svc.AiSettingsConflict("project_owned_ai_retired"))


@router.post("/system/ai-settings/cli-preset-command")
def build_system_cli_preset_command(
    body: CliPresetCommandIn,
    user=Depends(require_permission("system.settings.manage")),
):
    """Canonical claude/codex/copilot command for kind + model_name + permission state
    (flowgate.default.0519 T0007 §1). Always calls ai_settings_service.build_preset_command()
    — this router never reimplements a CLI's flags. Read-only: never saves a provider row;
    the editor only persists the result through the ordinary settings PUT."""
    try:
        command = _svc.build_preset_command(
            body.kind, body.model_name, skip_permissions=body.skip_permissions,
        )
    except _svc.AiSettingsValidationError as exc:
        raise _validation_error(exc)
    return _preset_command_payload(command)


@router.post("/projects/{project_id}/ai-settings/cli-preset-command")
def build_project_cli_preset_command(
    project_id: str,
    body: CliPresetCommandIn,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        command = _svc.build_preset_command_for_project(
            project_id, body.kind, body.model_name, skip_permissions=body.skip_permissions,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except _svc.AiSettingsValidationError as exc:
        raise _validation_error(exc)
    return _preset_command_payload(command)


@router.get("/projects/{project_id}/ai-settings/effective")
def get_project_ai_settings_effective(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    try:
        return _svc.resolve_effective(project_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/projects/{project_id}/ai-doctype-providers")
def get_project_ai_doctype_providers(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    """The continuous chain's per-document-type provider assignment rules + the effective provider
    options the UI renders (0317 D0004 §6)."""
    try:
        return _svc.get_doctype_providers(project_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.put("/projects/{project_id}/ai-doctype-providers")
def put_project_ai_doctype_providers(
    project_id: str,
    body: DoctypeProvidersPut,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    assignments = None if body.assignments is None else [a.model_dump() for a in body.assignments]
    try:
        return _svc.save_doctype_providers(
            project_id, assignments, updated_by=user.get("user_id"),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except _svc.AiSettingsValidationError as exc:
        raise _validation_error(exc)


class UserAiPreferencesPatch(BaseModel):
    # Keep raw JSON types: invalid values use the agreed domain error codes.
    title_provider: object = None
    repeat_count_max: object = None


@router.get("/me/ai-preferences")
def get_my_ai_preferences(user=Depends(get_current_user)):
    from flowgate.account.settings.ai import preferences as ai_preferences_service
    return ai_preferences_service.payload(user["user_id"])


@router.patch("/me/ai-preferences")
def patch_my_ai_preferences(body: UserAiPreferencesPatch, user=Depends(get_current_user)):
    from fastapi.responses import JSONResponse
    from flowgate.account.settings.ai import preferences as ai_preferences_service
    try:
        return ai_preferences_service.patch(user["user_id"], body.model_dump(exclude_unset=True))
    except ai_preferences_service.InvalidPreference as exc:
        return JSONResponse(status_code=422, content=exc.detail)
