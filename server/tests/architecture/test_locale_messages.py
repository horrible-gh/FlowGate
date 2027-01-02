"""Every message table of the request languages holds ko, en and ja alike.

Add a table to ``TABLES`` as ``(module, name)``. A table is ``{language: text}`` or a dict of such tables.
"""
import importlib
import inspect
import re
import string

import pytest

LANGUAGES = ("ko", "en", "ja")
HANGUL = re.compile("[\uac00-\ud7a3]")
TABLES = (
    ("flowgate.delivery.gate.decisions.intake.automatic", "MEMOS"),
    ("flowgate.flow.card.scenario.service_base", "GUIDES"),
    ("flowgate.flow.graph.engine.run.service_read", "QA_RESPONDER_LABELS"),
    ("flowgate.infra.process.command_limits", "MEMORY_EXCEEDED_TEXTS"),
    ("flowgate.infra.process.command_limits", "REFUSAL_TEXTS"),
    ("flowgate.shared.stored_messages", "AI_FAILURES"),
    ("flowgate.shared.stored_messages", "MERGE_CHECK_TEXTS"),
    ("flowgate.shared.stored_messages", "NO_AI_REASONS"),
    ("flowgate.shared.stored_messages", "POLICY_PREFIXES"),
    ("flowgate.shared.stored_messages", "RESPONDER_MESSAGES"),
    ("flowgate.workspace.conversation.turns.markdown", "DELETED_BODIES"),
    ("flowgate.workspace.document.core.url_import", "MESSAGES"),
    ("flowgate.workspace.question.repository.question_search_audits", "NO_RECORD_LABELS"),
    ("flowgate.workspace.question.search", "UNKNOWN_AUTHOR_LABELS"),
)


def placeholders(text: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(text) if field is not None}


def problems(table: dict, path: str) -> list[str]:
    if not table:
        return [f"{path}: no text"]
    if not set(table) & set(LANGUAGES):
        return [found for key, value in table.items() for found in problems(value, f"{path}[{key}]")]
    if set(table) != set(LANGUAGES):
        return [f"{path}: languages {sorted(table)}"]
    found = [f"{path}: {language} is empty" for language in LANGUAGES if not str(table[language]).strip()]
    found += [f"{path}: {language} placeholders differ from ko" for language in LANGUAGES
              if placeholders(table[language]) != placeholders(table["ko"])]
    found += [f"{path}: {language} holds Korean" for language in ("en", "ja") if HANGUL.search(table[language])]
    return found


@pytest.mark.parametrize("module, name", TABLES)
def test_message_table_is_complete(module, name):
    table = getattr(importlib.import_module(module), name)

    assert problems(table, name) == []


def test_url_import_has_a_message_for_every_code_it_raises():
    url_import = importlib.import_module("flowgate.workspace.document.core.url_import")

    raised = set(re.findall(r"UrlImportError\('(\w+)'", inspect.getsource(url_import)))

    assert raised == set(url_import.MESSAGES)


@pytest.mark.parametrize("table, count", [
    ({"ko": "가", "en": "a"}, 1),
    ({"ko": "가", "en": "a", "ja": " "}, 1),
    ({"ko": "{status}", "en": "a", "ja": "{status}"}, 1),
    ({"ko": "가", "en": "가", "ja": "あ"}, 1),
    ({"code": {"ko": "가", "en": "a", "ja": "あ"}, "other": {"ko": "가"}}, 1),
    ({"code": {"ko": "가", "en": "a", "ja": "あ"}, "other": {}}, 1),
    ({}, 1),
])
def test_a_gap_in_a_table_is_found(table, count):
    assert len(problems(table, "T")) == count
