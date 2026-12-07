"""The mention texts an AI invocation adds around the worker prompt: rework, previous run, context sections."""
import json

import pytest

from config import settings  # noqa: F401  (the first import of config mirrors FLOWGATE_* into the environment)
from flowgate.ai.prompt import invoke_mention as mention
from flowgate.ai.prompt import terminal_prompt

BASE = "http://testserver/flowgate/api/v1"
TOKEN = "tok-invoke"


def history(*reasons):
    return [{"rejected_at": f"2026-01-0{i + 1}T00:00:00+09:00", "reason": reason} for i, reason in enumerate(reasons)]


# ── rejection section ──────────────────────────────────────────────────────────────────────────────────────────────

def test_rejection_section_is_empty_without_reason_and_history():
    assert mention.build_rejection_section([], None) == ""


def test_rejection_section_names_the_last_reason_first():
    text = mention.build_rejection_section(history("Only one"), "Only one")

    assert text.splitlines()[:2] == ["## Revision Request", "---"]
    assert "### Last rejection reason (apply first on rework)\nOnly one" in text
    assert "Prior rejection history" not in text


@pytest.mark.parametrize("reasons,heading", [
    (("a", "b"), "### Prior rejection history (1 item, chronological)"),
    (("a", "b", "c"), "### Prior rejection history (2 items, chronological)"),
])
def test_rejection_section_lists_only_the_prior_items_in_order(reasons, heading):
    text = mention.build_rejection_section(history(*reasons), reasons[-1])

    assert heading in text
    assert "1. [2026-01-01T00:00:00+09:00] a" in text
    assert f"[2026-01-0{len(reasons)}T00:00:00+09:00] {reasons[-1]}" not in text


# ── previous-run handoff ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("handoff", [None, {}])
def test_previous_run_section_is_empty_without_a_handoff(handoff):
    assert mention.build_previous_run_section(handoff, "en") == ""


def test_previous_run_section_reports_timeout_diagnosis_and_dirty_files():
    handoff = {"run_id": "run_1", "timeout_diagnosis": "No output for 600 s", "source_dirty": True,
               "source_dirty_files": ["a.py", "b/c.py"]}

    text = mention.build_previous_run_section(handoff, "en")

    assert text.startswith("## Previous AI run\n---\n")
    assert "The previous run on this document (run_1) was stopped by its time limit." in text
    assert "- Stop diagnosis: No output for 600 s" in text
    assert "- Source state: 2 change(s) made after that run started were left in the working tree." in text
    assert "  - `a.py`\n  - `b/c.py`" in text and "Read and verify each file's current content" in text


@pytest.mark.parametrize("dirty,files,expected", [
    (None, [], "The working-tree state could not be read"),
    (False, [], "That run left no change behind."),
    (True, [], "no file list was recorded"),
])
def test_previous_run_source_state_has_three_non_file_readings(dirty, files, expected):
    text = mention.build_previous_run_section(
        {"run_id": "run_1", "source_dirty": dirty, "source_dirty_files": files}, "en")

    assert expected in text and "  - `" not in text and "Stop diagnosis" not in text


def test_previous_run_section_collapses_data_lines_and_caps_the_file_list():
    files = [f"f{i}.py" for i in range(30)]
    files[0] = "bad`name\nnext line"

    text = mention.build_previous_run_section(
        {"run_id": "run\n2", "timeout_diagnosis": "a\r\nb", "source_dirty": True, "source_dirty_files": files}, "en")

    assert "(run 2)" in text and "Stop diagnosis: a b" in text
    assert "  - `bad'name next line`" in text
    assert text.count("\n  - `") == 20 and "f19.py" in text and "f20.py" not in text


def test_previous_run_section_falls_back_to_korean_for_an_unknown_locale():
    assert mention.build_previous_run_section({"run_id": "r", "source_dirty": False}, "fr").startswith(
        "## 직전 AI 실행")


# ── rework composition ─────────────────────────────────────────────────────────────────────────────────────────────

def test_rework_composition_orders_rejection_then_handoff_then_base():
    doc = {"rejection_history": history("old", "new")}

    text = mention.compose_rework_mention("BASE", doc, "new", handoff="## Previous AI run\n---\nx\n")

    assert text.index("## Revision Request") < text.index("## Previous AI run") < text.index("BASE")
    assert text.endswith("\nBASE")


def test_rework_composition_without_a_reason_or_handoff_returns_the_base():
    assert mention.compose_rework_mention("BASE", {}, None) == "BASE"


def test_rework_composition_uses_the_stored_reason_and_history_column():
    doc = {"rejection_reason": "stored", "rejection_history": json.dumps(history("first", "stored"))}

    text = mention.compose_rework_mention("BASE", doc, None)

    assert "### Last rejection reason (apply first on rework)\nstored" in text and "1. [" in text and "first" in text


def test_rework_composition_ignores_a_malformed_history_column():
    text = mention.compose_rework_mention("BASE", {"rejection_reason": "r", "rejection_history": "{not json"}, None)

    assert "\nr\n" in text and "Prior rejection history" not in text


def test_rework_request_for_an_unknown_document_is_a_lookup_error(storage_root, store):
    with pytest.raises(LookupError, match="doc_not_found:flowgate.none.0001.0001-N"):
        mention.issue_rework_request(doc_id="flowgate.none.0001.0001-N", issued_to="usr_x", api_base_url=BASE)


def test_rework_request_mints_an_edit_token_and_carries_it_in_the_mention(document, admin_user):
    issued = mention.issue_rework_request(
        doc_id=document["doc_id"], issued_to=admin_user["user_id"], api_base_url=BASE, locale="en",
        reject_reason="Wrong scope")

    assert set(issued) == {"raw_token", "token_id", "scratch_dir", "mention"}
    assert issued["raw_token"] in issued["mention"] and document["doc_id"] in issued["mention"]
    assert "Wrong scope" in issued["mention"]


# ── prepended sections ─────────────────────────────────────────────────────────────────────────────────────────────

def test_messages_section_joins_the_non_blank_messages_above_the_mention():
    text = mention.prepend_messages_section("MENTION", [" one ", "", "  ", "two"], "en")

    assert text == "## User message\n---\none\n\ntwo\n\nMENTION"


def test_messages_section_leaves_the_mention_alone_when_every_message_is_blank():
    assert mention.prepend_messages_section("MENTION", ["", "  "], "en") == "MENTION"
    assert mention.prepend_messages_section("", ["hi"], "ja") == "## ユーザーメッセージ\n---\nhi"


def test_brief_section_precedes_the_mention_and_blank_briefs_change_nothing():
    assert mention.prepend_brief_section("MENTION", " plan ", "en") == "## Brief\n---\nplan\n\nMENTION"
    assert mention.prepend_brief_section("MENTION", "  ", "en") == "MENTION"
    assert mention.prepend_brief_section("", "plan", "ko") == "## 지시서\n---\nplan"


def test_pre_instruction_section_carries_text_and_attachment_reference():
    attachment = {"original_filename": "spec.pdf", "doc_id": "d-1", "filename": "a1.pdf"}

    text = mention.prepend_pre_instruction_section("MENTION", text=" Do it ", attachment=attachment, locale="en")

    assert text.startswith("## WorkPlan pre-instruction\n---\nDo it\n\nThis step has one WorkPlan pre-instruction")
    assert "- Original filename: spec.pdf" in text and 'attachment "a1.pdf" on document d-1' in text
    assert text.endswith("\n\nMENTION")


def test_pre_instruction_section_without_text_or_attachment_changes_nothing():
    assert mention.prepend_pre_instruction_section("MENTION", text=" ", attachment=None, locale="en") == "MENTION"


@pytest.mark.parametrize("locale,expected", [
    ("en", "## Rejected\nBilling plan has been rejected.\nReason: Too vague"),
    ("ko", "## 반려\nBilling plan 가 반려되었습니다.\n사유: Too vague"),
    ("xx", "## 반려\nBilling plan 가 반려되었습니다.\n사유: Too vague"),
])
def test_reject_context_follows_the_locale_with_korean_fallback(locale, expected):
    assert mention.build_reject_context("Billing plan", "Too vague", locale) == expected


def test_design_handoff_context_names_a_batch_or_the_first_step():
    batch = mention.build_design_handoff_context(types=["D", "P"], mode="batch", doc_ref="d-1", locale="en")
    single = mention.build_design_handoff_context(
        types=["D", "P"], mode="single", doc_ref="d-1", locale="en", first_label="Design")

    assert "following types as a batch: D / P\nTarget: d-1" in batch
    assert single == "Worker, the next step is Design(D). Please start the next step.\nTarget: d-1"
    assert "is D(D)" in mention.build_design_handoff_context(types=["D"], mode="single", doc_ref="x", locale="en")


# ── conversation mention ───────────────────────────────────────────────────────────────────────────────────────────

def conversation_mention(flow, conversation, admin_user, **over):
    args = dict(doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
                raw_token="not-a-real-token", token_id="tok-turn", api_base_url=BASE,
                user_id=admin_user["user_id"], source_access="read", locale="en")
    return mention.build_conversation_mention(**{**args, **over})


def test_conversation_mention_reads_the_selected_window_with_the_credential(flow, conversation, admin_user):
    text = conversation_mention(flow, conversation, admin_user)

    doc_id = conversation["doc_id"]
    assert f"Conversation document: {doc_id}" in text
    assert f"GET {BASE}/conversation/{doc_id}/turns?after_seq=0&include_head=1" in text
    assert "Authorization: Bearer not-a-real-token" in text and '"idempotency_key": "tok-turn"' in text
    assert terminal_prompt.task_kind(text) == "chat"


def test_conversation_mention_asks_for_a_commit_message_only_in_a_writing_mode(flow, conversation, admin_user):
    reading = conversation_mention(flow, conversation, admin_user, source_access="read")
    writing = conversation_mention(flow, conversation, admin_user, source_access="read_write")

    assert '"commit_message"' not in reading and '"commit_message"' in writing


def test_conversation_mention_bakes_the_provider_name_into_the_payload(flow, conversation, admin_user):
    named = conversation_mention(flow, conversation, admin_user, provider="Claude (test)")
    anonymous = conversation_mention(flow, conversation, admin_user)

    assert '"display_name": "Claude (test)"' in named
    assert '"display_name": "<your model name>"' in anonymous


def test_conversation_mention_of_a_real_chat_token_carries_that_token(flow, conversation, admin_user, chat_token):
    text = conversation_mention(flow, conversation, admin_user, raw_token=chat_token["raw_token"],
                                token_id=chat_token["token_id"])

    assert chat_token["raw_token"] in text and conversation["doc_id"] in text
    assert terminal_prompt.task_kind(text) == "chat"
