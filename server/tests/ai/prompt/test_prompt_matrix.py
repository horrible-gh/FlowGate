"""Which help leaves a prompt points at: the invocation x facts table and the mention selection table."""
import pytest

from flowgate.ai.prompt.blocks.matrix import (Facts, MentionFacts, migrated_leaves, select, select_mention,
                                              transition_leaves)

BASIC = ("documents/unreadable", "attachments/read", "question/register", "question/precheck", "submit/format")
WRITE_CHAT = ("documents/edit", "documents/edit_by_id", "cards/place", "cards/roles", "cards/run")
CHAT_BASE_FIRST = ["notices", "conversation/read", "conversation/turn", "conversation/encoding"]
CHAT_BASE_MORE = ["documents/list", "documents/partial", "documents/unreadable", "attachments/link",
                  "source_tools", "cards/state", "cards/ai_options"]


@pytest.mark.parametrize("kind,expected", [
    ("new", BASIC),
    ("edit", BASIC),
    ("first_write", BASIC),
    ("first_work", BASIC),
    ("redo", BASIC),
    ("rework", BASIC),
    ("review", BASIC),
    ("workflow", ("documents/unreadable", "question/register", "question/precheck", "submit/format")),
    ("sequence", ("documents/doc_type", "question/register", "question/precheck", "submit/format")),
    ("answer", ("documents/unreadable", "question/answers")),
    ("failure_origin", ()),
    ("prompt_copy", ()),
])
def test_invocation_kind_selects_its_fixed_leaves(kind, expected):
    assert select(Facts(kind)) == expected


def test_unknown_invocation_kind_is_refused():
    with pytest.raises(KeyError):
        select(Facts("no-such-kind"))


@pytest.mark.parametrize("kind", ["new", "workflow", "answer", "review"])
def test_chat_facts_do_not_change_other_invocation_kinds(kind):
    assert select(Facts(kind, can_write=True, unanswered=True, current_run=True)) == select(Facts(kind))


@pytest.mark.parametrize("can_write,unanswered,current_run,extra", [
    (False, False, False, ()),
    (False, True, False, ("cards/questions",)),
    (False, None, False, ("cards/questions",)),
    (False, False, True, ("conversation/recovery",)),
    (False, False, None, ("conversation/recovery",)),
    (False, None, None, ("cards/questions", "conversation/recovery")),
    (True, False, False, WRITE_CHAT),
    (True, True, True, WRITE_CHAT + ("cards/questions", "conversation/recovery")),
])
def test_chat_selection_follows_write_and_stored_state_facts(can_write, unanswered, current_run, extra):
    leaves = select(Facts("chat", can_write, unanswered, current_run))

    assert leaves == ("documents/unreadable", "cards/state", "cards/ai_options") + extra


@pytest.mark.parametrize("mode,facts,first,more", [
    ("chat.read", {"unanswered": False, "current_run": False}, CHAT_BASE_FIRST, CHAT_BASE_MORE),
    ("chat.read", {}, CHAT_BASE_FIRST, CHAT_BASE_MORE + ["cards/questions", "cards/recovery"]),
    ("chat.read", {"unanswered": False, "current_run": False, "attachment_request": True, "question_policy": True},
     CHAT_BASE_FIRST, CHAT_BASE_MORE + ["attachments/upload_request", "question/policy"]),
    ("chat.execute", {"unanswered": False, "current_run": False}, CHAT_BASE_FIRST + ["conversation/commands"],
     CHAT_BASE_MORE),
    ("chat.execute", {"unanswered": False, "current_run": False, "live_commands": False}, CHAT_BASE_FIRST,
     CHAT_BASE_MORE),
    ("chat.edit", {"unanswered": False, "current_run": False}, CHAT_BASE_FIRST + ["conversation/commands"],
     CHAT_BASE_MORE + list(WRITE_CHAT)),
    ("chat.edit_once", {"unanswered": False, "current_run": False, "live_commands": False}, CHAT_BASE_FIRST,
     CHAT_BASE_MORE + list(WRITE_CHAT)),
    ("chat.edit_once", {"attachment_request": True, "question_policy": True}, CHAT_BASE_FIRST + ["conversation/commands"],
     CHAT_BASE_MORE + list(WRITE_CHAT) + ["attachments/upload_request", "cards/questions", "cards/recovery",
                                          "question/policy"]),
])
def test_chat_mention_selection_table(mode, facts, first, more):
    selected = select_mention(MentionFacts(mode=mode, **facts))

    assert selected == (tuple(first), tuple(more))


CARD_FIRST = ["notices", "submit/format", "documents/access"]
CARD_MORE = ["documents/partial", "documents/unreadable", "attachments/read", "question/register",
             "question/precheck", "source_tools"]


@pytest.mark.parametrize("kind", ["new", "first_write", "first_work", "edit", "redo", "rework"])
def test_card_read_selection_is_the_same_for_every_card_kind(kind):
    assert select_mention(MentionFacts(mode="card.read", kind=kind)) == (tuple(CARD_FIRST), tuple(CARD_MORE))


@pytest.mark.parametrize("facts,first,more", [
    ({}, ["notices", "submit/format", "submit/changed_files", "documents/access"], CARD_MORE),
    ({"doc_type": "TR"}, ["notices", "submit/format", "submit/changed_files", "documents/access"],
     CARD_MORE + ["submit/self_check"]),
    ({"doc_type": "D", "design_template": True, "authoring_guide": True},
     ["notices", "submit/format", "submit/changed_files", "documents/access", "design_template/D"],
     CARD_MORE + ["authoring_guide/D"]),
    ({"doc_type": "TR", "attachment_request": True},
     ["notices", "submit/format", "submit/changed_files", "documents/access"],
     CARD_MORE + ["submit/self_check", "attachments/upload_request"]),
])
def test_card_edit_selection_adds_changed_files_and_type_leaves(facts, first, more):
    selected = select_mention(MentionFacts(mode="card.edit", kind="rework", **facts))

    assert selected == (tuple(first), tuple(more))


def test_card_read_never_selects_the_edit_only_leaves():
    first, more = select_mention(MentionFacts(mode="card.read", kind="edit", doc_type="TR", attachment_request=True))

    assert "submit/changed_files" not in first and "submit/self_check" not in more
    assert more[-1] == "attachments/upload_request"


@pytest.mark.parametrize("facts", [
    {"mode": "card.read", "kind": "review"},
    {"mode": "card.edit", "kind": "chat"},
    {"mode": "chat", "kind": "chat"},
    {"mode": "bogus"},
])
def test_unsupported_mode_or_kind_is_refused(facts):
    with pytest.raises(ValueError, match="unsupported_mention_mode_or_kind"):
        select_mention(MentionFacts(**facts))


@pytest.mark.parametrize("mode,present,absent", [
    ("chat.read", ["cards/recovery", "question/policy", "attachments/upload_request"], ["conversation/commands"]),
    ("chat.execute", ["conversation/commands", "cards/recovery"], ["documents/edit"]),
    ("chat.edit", ["conversation/commands", "documents/edit", "cards/place", "cards/run"], []),
    ("chat.edit_once", ["conversation/commands", "cards/recovery", "cards/roles"], []),
    ("card.read", ["documents/access", "attachments/upload_request", "question/register"],
     ["submit/changed_files", "submit/self_check"]),
    ("card.edit", ["submit/changed_files", "submit/self_check", "attachments/upload_request"], ["cards/recovery"]),
])
def test_transition_leaves_cover_the_conditional_leaves_of_each_mode(mode, present, absent):
    leaves = transition_leaves(mode)

    assert set(present) <= set(leaves)
    assert not set(absent) & set(leaves)
    assert len(leaves) == len(set(leaves))


def test_transition_leaves_of_an_unknown_mode_are_refused():
    with pytest.raises(ValueError):
        transition_leaves("chat")


@pytest.mark.parametrize("facts", [
    MentionFacts(mode="chat.read"),
    MentionFacts(mode="chat.edit", unanswered=False, current_run=False),
    MentionFacts(mode="card.edit", kind="edit", doc_type="TR"),
])
def test_migrated_leaves_drop_only_the_optional_discovery_names(facts):
    first, more = select_mention(facts)

    migrated = migrated_leaves(facts)

    assert migrated == tuple(name for name in first + more if name not in {"source_tools", "cards/ai_options"})
    assert "notices" in migrated and "source_tools" not in migrated and "cards/ai_options" not in migrated
