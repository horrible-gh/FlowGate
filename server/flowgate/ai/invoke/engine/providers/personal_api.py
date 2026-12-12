"""Personal local API execution (F130).

A user's own API connection whose ``exec_location`` is ``local`` is called by this server,
exactly like a system local API (same tool loop, document/source tools and failure
classification), with three differences:

* only its owner runs it: a run requested by anyone else is refused before any call,
* its key is read as its owner's row (``get_user_provider_secret``), and
* every call goes over ``api.public_http_post``: public internet addresses only, no
  redirect, no environment proxy (``flowgate.ai.providers.endpoint_guard``).

Unlike a personal local CLI (a program and a shell on this server, still not runnable),
an API connection only sends HTTP requests; the guard keeps those requests off this
server's own ports and the internal network.
"""
from __future__ import annotations

from typing import Optional

from flowgate.ai.invoke.engine.runtime import logger
from flowgate.ai.invoke.engine.providers import remote as provider_remote

# Run failure code: the run was requested by someone who does not own the connection.
REQUESTER_NOT_OWNER = "personal_api_requester_not_owner"


def owner_of(provider: dict) -> Optional[str]:
    """The owner of a personal connection (from the stored row), None for a system one."""
    return provider_remote._binding(provider)["requester"]


def is_personal_local_api(provider: dict) -> bool:
    """A user's own API connection that this server calls."""
    if provider.get("exec_type") != "api" or (provider.get("exec_location") or "local") != "local":
        return False
    return owner_of(provider) is not None


def precheck(provider: dict, run: dict) -> Optional[tuple[str, str]]:
    """Before the first model call: owner rule and a public address. None = go on."""
    from flowgate.ai.providers import endpoint_guard
    owner = owner_of(provider)
    if not owner or run.get("issued_to") != owner:
        logger.warning("ai-invoke %s: personal API %s refused (requester is not its owner)",
                       run.get("run_id"), provider.get("id"))
        return "spawn_failed", REQUESTER_NOT_OWNER
    if endpoint_guard.url_blocked(provider.get("api_base_url")):
        logger.warning("ai-invoke %s: personal API %s refused (address is not public)",
                       run.get("run_id"), provider.get("id"))
        return "spawn_failed", endpoint_guard.CODE_BLOCKED
    return None


def provider_secret(provider: dict) -> Optional[str]:
    """The key of a personal connection, read as its owner's row (ApiKeyCryptoError passes)."""
    from flowgate.account.settings.ai import service as ai_settings_service
    owner = owner_of(provider)
    if not owner:
        return None
    return ai_settings_service.get_user_provider_secret(owner, provider.get("id"))


def complete_prompt(provider: dict, prompt: str, *, timeout: float, max_tokens: int, handle=None):
    """One run-less prompt (chat title, policy assistant, execution check). Returns a ProbeOutcome."""
    from flowgate.ai.invoke.engine import runtime as rt
    from flowgate.ai.invoke.engine.providers import api as provider_api
    from flowgate.infra.crypto.api_key import ApiKeyCryptoError
    handle = handle or rt.ProbeHandle()
    try:
        credential = provider_secret(provider)
    except ApiKeyCryptoError:
        return rt.ProbeOutcome(rt.PROBE_LAUNCH_FAILED)
    return provider_api.probe_api_completion(
        kind=provider.get("kind") or "openai", base_url=provider.get("api_base_url"),
        model=provider.get("api_model"), credential=credential, prompt=prompt, timeout=timeout,
        handle=handle, max_tokens=max_tokens, post=provider_api.public_http_post)
