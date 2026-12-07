"""Error and completion texts of the remote tool follow the display locale of the worker token (ko otherwise)."""
import re

import pytest

LIMIT = 100 * 1024 * 1024
HANGUL = re.compile("[\uac00-\ud7a3]")

ERROR_CODE = {401: "unauthorized", 403: "forbidden", 404: "not_found", 409: "conflict", 413: "too_large",
              422: "invalid_request", 503: "unavailable"}

GENERIC = {
    "ko": {
        401: "\ud1a0\ud070\uc774 \uc5c6\uac70\ub098 \uc720\ud6a8\ud558\uc9c0 \uc54a\uc2b5\ub2c8\ub2e4.",
        403: "\ud574\ub2f9 \uc791\uc5c5\uc744 \uc218\ud589\ud560 \uad8c\ud55c\uc774 \uc5c6\uc2b5\ub2c8\ub2e4.",
        404: "\ub300\uc0c1 \uacbd\ub85c\ub97c \ucc3e\uc744 \uc218 \uc5c6\uc2b5\ub2c8\ub2e4.",
        409: "\ub300\uc0c1 \ud30c\uc77c\uc774 \uc774\ubbf8 \uc874\uc7ac\ud569\ub2c8\ub2e4 (mode=create).",
        413: "\uc694\uccad \ub610\ub294 \ub300\uc0c1 \ud06c\uae30\uac00 \ud5c8\uc6a9\uce58\ub97c \ucd08\uacfc\ud588\uc2b5\ub2c8\ub2e4.",
        422: "\uc694\uccad \ud615\uc2dd\uc774 \uc62c\ubc14\ub974\uc9c0 \uc54a\uc2b5\ub2c8\ub2e4.",
        503: "\uc11c\ubc84\uac00 \uc77c\uc2dc\uc801\uc73c\ub85c \uc694\uccad\uc744 \ucc98\ub9ac\ud560 \uc218 \uc5c6\uc2b5\ub2c8\ub2e4.",
    },
    "en": {
        403: "You do not have permission to perform this operation.",
        404: "The target path could not be found.",
        409: "The target file already exists (mode=create).",
        413: "The request or target size exceeds the allowed limit.",
        422: "The request format is invalid.",
        503: "The server is temporarily unable to process the request.",
    },
    "ja": {
        403: "\u3053\u306e\u64cd\u4f5c\u3092\u884c\u3046\u6a29\u9650\u304c\u3042\u308a\u307e\u305b\u3093\u3002",
        404: "\u5bfe\u8c61\u306e\u30d1\u30b9\u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093\u3002",
        409: "\u5bfe\u8c61\u306e\u30d5\u30a1\u30a4\u30eb\u306f\u65e2\u306b\u5b58\u5728\u3057\u307e\u3059 (mode=create)\u3002",
        413: "\u30ea\u30af\u30a8\u30b9\u30c8\u307e\u305f\u306f\u5bfe\u8c61\u306e\u30b5\u30a4\u30ba\u304c\u8a31\u5bb9\u7bc4\u56f2\u3092\u8d85\u3048\u3066\u3044\u307e\u3059\u3002",
        422: "\u30ea\u30af\u30a8\u30b9\u30c8\u306e\u5f62\u5f0f\u304c\u6b63\u3057\u304f\u3042\u308a\u307e\u305b\u3093\u3002",
        503: "\u30b5\u30fc\u30d0\u30fc\u304c\u4e00\u6642\u7684\u306b\u30ea\u30af\u30a8\u30b9\u30c8\u3092\u51e6\u7406\u3067\u304d\u307e\u305b\u3093\u3002",
    },
}

# Start of the message of each refusal reason, per locale (the text after the first sentence is not pinned).
REASON_TEXT = {
    "no_match": {
        "en": "No content matching old_string was found (0 matches).",
        "ko": "old_string\uacfc \uc77c\uce58\ud558\ub294 \ub0b4\uc6a9\uc744 \ucc3e\uc9c0 \ubabb\ud588\uc2b5\ub2c8\ub2e4",
        "ja": "old_string \u306b\u4e00\u81f4\u3059\u308b\u5185\u5bb9\u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093\u3067\u3057\u305f",
    },
    "multiple_matches": {
        "en": "old_string matches 2 locations.",
        "ko": "old_string\uc774 2\uacf3\uc5d0\uc11c \uc77c\uce58\ud569\ub2c8\ub2e4.",
        "ja": "old_string \u306f 2 \u7b87\u6240\u306b\u4e00\u81f4\u3057\u307e\u3059\u3002",
    },
    "no_op_edit": {
        "en": "old_string and new_string must be different.",
        "ko": "old_string\uacfc new_string\uc774 \ub3d9\uc77c\ud569\ub2c8\ub2e4.",
        "ja": "old_string \u3068 new_string \u306f\u7570\u306a\u308b\u5024\u306b\u3057\u3066\u304f\u3060\u3055\u3044\u3002",
    },
    "path_locked": {
        "en": "The path is read-only or held by another process and cannot be deleted. Retrying will not help",
        "ko": "\uc77d\uae30 \uc804\uc6a9\uc774\uac70\ub098 \ub2e4\ub978 \ud504\ub85c\uc138\uc2a4\uac00",
        "ja": "\u8aad\u307f\u53d6\u308a\u5c02\u7528\u304b\u4ed6\u306e\u30d7\u30ed\u30bb\u30b9\u304c",
    },
    "not_tool_artifact": {
        "en": "Recursive delete is allowed only for tool-generated artifacts. 'app' is judged real work",
        "ko": "\uc7ac\uadc0 \uc0ad\uc81c\ub294 \ub3c4\uad6c\uac00 \ub0a8\uae34 \ud754\uc801\uc5d0\ub9cc",
        "ja": "\u518d\u5e30\u524a\u9664\u306f\u30c4\u30fc\u30eb\u304c\u6b8b\u3057\u305f\u75d5\u8de1\u306b\u306e\u307f",
    },
    "base_changed": {
        "en": "The file changed after you read it (base_sha256 mismatch).",
        "ko": "\uc77d\uc740 \ub4a4 \ud30c\uc77c\uc774 \ubc14\ub00c\uc5c8\uc2b5\ub2c8\ub2e4",
        "ja": "\u8aad\u307f\u53d6\u308a\u5f8c\u306b\u30d5\u30a1\u30a4\u30eb\u304c\u5909\u66f4\u3055\u308c\u307e\u3057\u305f",
    },
}
REASON_STATUS = {"no_match": 404, "multiple_matches": 409, "no_op_edit": 422, "path_locked": 409,
                 "not_tool_artifact": 422, "base_changed": 409}

COMPLETE_TEXT = {
    "en": "The operation is complete.",
    "ko": "\uc791\uc5c5\uc744 \uc644\ub8cc\ud588\uc2b5\ub2c8\ub2e4.",
    "ja": "\u4f5c\u696d\u304c\u5b8c\u4e86\u3057\u307e\u3057\u305f\u3002",
}

LOCALES = [("ko", "ko"), ("en", "en"), ("ja", "ja"), (None, "ko"), ("zh", "ko")]


def has_hangul(value) -> bool:
    if isinstance(value, str):
        return bool(HANGUL.search(value))
    if isinstance(value, dict):
        return any(has_hangul(key) or has_hangul(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(has_hangul(item) for item in value)
    return False


def refuse_with(source, remote, locale, status):
    """One request the server refuses with a generic (detail-free) ``status``, as a token of ``locale``."""
    plain = source.plain_token(locale=locale)["raw_token"]
    if status == 403:
        return remote(plain, "write", {"path": "x.txt", "content": "x"})
    if status == 404:
        return remote(plain, "read", {"path": "app/missing.py"})
    if status == 409:
        worker = source.worker_token("TR", locale=locale)["raw_token"]
        return remote(worker, "write", {"path": "shared.txt", "content": "x", "mode": "create"})
    if status == 413:
        with open(source.root / "big.bin", "wb") as handle:
            handle.truncate(LIMIT + 1)
        return remote(plain, "read", {"path": "big.bin"})
    if status == 422:
        return remote(plain, "read", {"path": "../escape"})
    return remote(plain, "glob", {"pattern": "*", "ref": "nosuchbranch"})


@pytest.mark.parametrize("status", [403, 404, 409, 413, 422, 503])
@pytest.mark.parametrize("locale, shown", LOCALES)
def test_generic_refusal_text_follows_the_token_locale(remote, source, locale, shown, status):
    answered, body = refuse_with(source, remote, locale, status)

    assert answered == status and body["ok"] is False
    assert body["error"]["code"] == ERROR_CODE[status]
    assert body["error"]["message"] == GENERIC[shown][status]
    if shown != "ko":
        assert not has_hangul(body)


def test_a_revoked_grant_is_answered_in_korean_because_no_token_names_a_locale(remote, source):
    status, body = remote(source.grant(["read"], status="revoked"), "read", {"path": "app/main.py"})

    assert status == 401 and body["error"]["code"] == "unauthorized"
    assert body["error"]["message"] == GENERIC["ko"][401]


def refuse_for_reason(source, remote, locked_folders, token, reason):
    if reason == "no_match":
        return remote(token, "patch", {"path": "app/main.py", "old_string": "absent text", "new_string": "x"})
    if reason == "multiple_matches":
        source.put("many.txt", "a b a\n")
        return remote(token, "patch", {"path": "many.txt", "old_string": "a", "new_string": "z"})
    if reason == "no_op_edit":
        return remote(token, "patch", {"path": "app/main.py", "old_string": "hi", "new_string": "hi"})
    if reason == "base_changed":
        return remote(token, "write", {"path": "shared.txt", "content": "x", "base_sha256": "0" * 64})
    if reason == "path_locked":
        (source.root / "empty").mkdir()
        locked_folders.lock()
        return remote(token, "remove", {"path": "empty"})
    return remote(token, "remove", {"path": "app", "recursive": True})


@pytest.mark.parametrize("reason", sorted(REASON_TEXT))
@pytest.mark.parametrize("locale, shown", LOCALES)
def test_refusal_reason_text_follows_the_token_locale(remote, source, locked_folders, locale, shown, reason):
    token = source.worker_token("TR", locale=locale)["raw_token"]

    status, body = refuse_for_reason(source, remote, locked_folders, token, reason)

    assert status == REASON_STATUS[reason]
    assert body["error"]["details"]["reason"] == reason
    assert body["error"]["message"].startswith(REASON_TEXT[reason][shown])
    if shown != "ko":
        assert not has_hangul(body)


@pytest.mark.parametrize("locale, shown", LOCALES)
def test_the_completion_note_of_a_change_follows_the_token_locale(remote, source, locale, shown):
    token = source.worker_token("TR", locale=locale)["raw_token"]

    status, body = remote(token, "write", {"path": "docs/new.md", "content": "hello"})

    assert status == 200
    assert body["continuation"]["next_action"] == "write_report"
    assert body["continuation"]["ment"].startswith(COMPLETE_TEXT[shown])
    if shown != "ko":
        assert not has_hangul(body)


def test_the_not_tool_artifact_text_names_the_refused_path_in_every_locale(remote, source):
    for locale in ("ko", "en", "ja"):
        token = source.worker_token("TR", locale=locale)["raw_token"]

        status, body = remote(token, "remove", {"path": "docs", "recursive": True})

        assert status == 422 and "'docs'" in body["error"]["message"]
