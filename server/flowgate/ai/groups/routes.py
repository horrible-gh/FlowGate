"""AI Group routes.

Group = name/description + members + custom roles + member-role mapping + optional
Supervisor. Runtime slots are a separate sub-resource (`runtime-binding`); team ON/OFF and
the default team are `state`.

Groups belong to no project (CH0006 (4)). F90-49: a group has an owner, fixed at creation
(`owner_scope` of the create request). An administrator's group ('system') holds system AI only;
everyone reads it and starts with it, and only system.settings.manage edits it. A user's own group
('user') holds system AI and its owner's own AI, and only its owner reads, edits or starts with it:
for anyone else, administrators included, it does not exist (404 ai_group_not_found).

Every route runs for the signed-in user (ai_group_service.viewer, with whether they hold
system.settings.manage). The read routes list or return what that user may see; the write routes
are open to every signed-in user and the service decides in one place (_editable_row: 404 when not
visible, 403 ai_group_edit_forbidden when visible but not editable). Every group in a response
carries `owner_scope` and `can_edit` for that user.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from typing import Literal
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.rbac import decorators as rbac
from flowgate.ai.groups import service as svc
from flowgate.ai.groups import role_profile as profiles

router = APIRouter(tags=['AiGroups'])
MANAGE_PERMISSION = 'system.settings.manage'
# Every write route takes the signed-in user; who may edit is the service's judgment.
_manage = get_current_user


class AIGroupCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    group_type: Literal['general', 'role'] = 'general'
    name: str
    description: str | None = None
    # Omitted: 'system' for a user holding system.settings.manage, else 'user'. Fixed afterwards.
    owner_scope: Literal['system', 'user'] | None = None


class AIGroupUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    group_type: Literal['general', 'role'] | None = None
    name: str
    description: str | None = None
    # Omitted = unchanged, null = clear the Supervisor, member id = designate that member.
    supervisor_member_id: str | None = None


class AIGroupStateInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    # Omitted/null = unchanged.
    enabled: bool | None = None
    is_default: bool | None = None


class AIGroupMemberInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    provider_id: str


class AIGroupRoleInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    name: str
    description: str | None = None
    # Evaluation criterion keys the role relies on (member fit). Empty = all criteria.
    criteria: list[str] = []


class AIGroupMemberRolesInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    role_ids: list[str]


class AIGroupRuntimeBindingInput(BaseModel):
    model_config = ConfigDict(extra='forbid')

    work_executor_provider_id: str | None = None
    reviewer_provider_id: str | None = None
    reworker_provider_id: str | None = None


def _error(exc: svc.AIGroupError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={
        'error': {'code': exc.code, 'message': str(exc)}})


def _can_manage(user) -> bool:
    return bool(user) and rbac._has_permission(user, MANAGE_PERMISSION, None)


def _call(user, fn, *args, **kwargs):
    try:
        with svc.viewer((user or {}).get('user_id'), _can_manage(user)):
            return fn(*args, **kwargs)
    except svc.AIGroupError as exc:
        return _error(exc)


@router.get('/ai-groups')
def list_ai_groups(user=Depends(get_current_user)):
    return _call(user, svc.list_groups)


@router.get('/ai-groups/{ai_group_id}')
def get_ai_group(ai_group_id: str, user=Depends(get_current_user)):
    return _call(user, svc.get_group, ai_group_id)


@router.post('/ai-groups', status_code=201)
def create_ai_group(body: AIGroupCreate, user=Depends(_manage)):
    return _call(user, svc.create_group, body.model_dump(exclude_none=True))


@router.put('/ai-groups/{ai_group_id}')
def update_ai_group(ai_group_id: str, body: AIGroupUpdate, user=Depends(_manage)):
    return _call(user, svc.update_group, ai_group_id, body.model_dump(exclude_unset=True),
                 supervisor_given='supervisor_member_id' in body.model_fields_set)


@router.put('/ai-groups/{ai_group_id}/state')
def set_ai_group_state(ai_group_id: str, body: AIGroupStateInput, user=Depends(_manage)):
    return _call(user, svc.set_state, ai_group_id, body.enabled, body.is_default)


@router.delete('/ai-groups/{ai_group_id}', status_code=204)
def delete_ai_group(ai_group_id: str, user=Depends(_manage)):
    result = _call(user, svc.delete_group, ai_group_id)
    return result if isinstance(result, JSONResponse) else Response(status_code=204)


@router.post('/ai-groups/{ai_group_id}/members', status_code=201)
def add_ai_group_member(ai_group_id: str, body: AIGroupMemberInput, user=Depends(_manage)):
    return _call(user, svc.add_member, ai_group_id, body.provider_id)


@router.delete('/ai-groups/{ai_group_id}/members/{member_id}')
def remove_ai_group_member(ai_group_id: str, member_id: str, user=Depends(_manage)):
    return _call(user, svc.remove_member, ai_group_id, member_id)


@router.put('/ai-groups/{ai_group_id}/members/{member_id}/roles')
def set_ai_group_member_roles(ai_group_id: str, member_id: str, body: AIGroupMemberRolesInput,
                              user=Depends(_manage)):
    return _call(user, svc.set_member_roles, ai_group_id, member_id, body.role_ids)


@router.post('/ai-groups/{ai_group_id}/roles', status_code=201)
def create_ai_group_role(ai_group_id: str, body: AIGroupRoleInput, user=Depends(_manage)):
    return _call(user, svc.create_role, ai_group_id, body.model_dump())


@router.put('/ai-groups/{ai_group_id}/roles/{role_id}')
def update_ai_group_role(ai_group_id: str, role_id: str, body: AIGroupRoleInput,
                         user=Depends(_manage)):
    return _call(user, svc.update_role, ai_group_id, role_id, body.model_dump())


@router.delete('/ai-groups/{ai_group_id}/roles/{role_id}')
def delete_ai_group_role(ai_group_id: str, role_id: str, user=Depends(_manage)):
    return _call(user, svc.delete_role, ai_group_id, role_id)


@router.put('/ai-groups/{ai_group_id}/runtime-binding')
def set_ai_group_runtime_binding(ai_group_id: str, body: AIGroupRuntimeBindingInput,
                                 user=Depends(_manage)):
    return _call(user, svc.set_runtime_binding, ai_group_id, body.model_dump())


class AIGroupProfileValue(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    kind: Literal['unset', 'inherit', 'not_used', 'assigned']
    provider_id: str | None = None


class AIGroupProfileReviewCount(BaseModel):
    """flowgate.v02test.0027: a profile row's default review count, written apart from its AI cells.
    Required and nullable: null clears it (type row inherits common, common falls back to 0)."""
    model_config = ConfigDict(extra='forbid', strict=True)
    review_count: int | None


@router.get('/ai-groups/{ai_group_id}/role-profiles')
def get_role_profiles(ai_group_id: str, user=Depends(get_current_user)):
    return _call(user, profiles.profiles, ai_group_id)


@router.get('/ai-groups/{ai_group_id}/role-profile-options')
def get_role_profile_options(ai_group_id: str, locale: Literal['ko', 'en', 'ja'] = 'ko',
                             user=Depends(get_current_user)):
    return _call(user, profiles.options, ai_group_id, locale, user_id=user["user_id"])


@router.put('/ai-groups/{ai_group_id}/role-profiles/{type_key}')
def add_role_profile(ai_group_id: str, type_key: str, user=Depends(_manage)):
    return _call(user, profiles.add, ai_group_id, type_key)


@router.put('/ai-groups/{ai_group_id}/role-profiles/{type_key}/roles/{role}')
def set_role_profile_cell(ai_group_id: str, type_key: str, role: str,
                          body: AIGroupProfileValue, user=Depends(_manage)):
    return _call(user, profiles.set_cell, ai_group_id, type_key, role, body.model_dump())


@router.put('/ai-groups/{ai_group_id}/role-profiles/{type_key}/review-count')
def set_role_profile_review_count(ai_group_id: str, type_key: str, body: AIGroupProfileReviewCount,
                                  user=Depends(_manage)):
    return _call(user, profiles.set_review_count, ai_group_id, type_key, body.model_dump(), user_id=user["user_id"])


@router.delete('/ai-groups/{ai_group_id}/role-profiles/{type_key}')
def delete_role_profile(ai_group_id: str, type_key: str, user=Depends(_manage)):
    return _call(user, profiles.remove, ai_group_id, type_key)
