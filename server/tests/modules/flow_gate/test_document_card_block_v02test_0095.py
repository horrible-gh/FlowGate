"""The ``card`` block of document reads: which card a document belongs to.

On the real SQLite DB with every migration (the ``test_fg_card_settings`` harness): a document that is a card's
line answers its card (``card_ref``, ``card_name`` = ``F92-2(card title)``, ``slot``, ``node_key``) through
``document_cards`` and on the group document list (both paging forms), the document meta and the document outline;
a document no card holds (a conversation CH) answers ``card: null``, kept as null in an AI token's slimmed read;
the list looks its page's cards up once for the group, never once per document.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("ALLOWED_ORIGIN", "http://localhost")
os.environ.setdefault("CONTEXT", "/flowgate")
os.environ.setdefault("DB_TYPE", "sqlite")

import config  # noqa: E402,F401 -- its import-time env export happens at collection, not in a test

import _flowgate_test_imports  # noqa: F401
from test_fg_card_settings import (  # noqa: E402,F401 -- fixtures used by name
    FB, _doc, _h, _sql, db_path, env, legacy_cards, node, put_draft,
)

from flowgate.flow.card.identity import document_cards  # noqa: E402

pytestmark = pytest.mark.usefixtures("legacy_cards")

AI = {"Authorization": "Bearer ai:tok_1"}
BODY = "---\ntitle: t\n---\n\n## Heading\n\nbody\n"


@pytest.fixture()
def routes(env, monkeypatch):
    """The list and document routes on the harness app: ``user:`` bearers are a person, ``ai:`` a worker token;
    every document body reads as ``BODY``."""
    from fastapi.responses import JSONResponse

    from flowgate.workspace.document.core import v1_routes as document_routes
    from flowgate.workspace.project.listing import routes as list_routes
    from flowgate.ai.source import auth_outbound
    from flowgate.flow.graph.ports import card_document_ports

    def verify(request):
        raw = request.headers.get("Authorization", "")
        if raw.startswith("Bearer user:"):
            return {"_is_user_jwt": True, "issued_to": raw[len("Bearer user:"):]}
        if raw.startswith("Bearer ai:"):
            return {"token_id": raw[len("Bearer ai:"):], "project_id": "flowgate"}
        return JSONResponse(status_code=401, content={"ok": False})

    for module in (list_routes, document_routes):
        monkeypatch.setattr(module, "verify_bearer", verify)
        monkeypatch.setattr(module, "can_read_project", lambda auth, project: True)
    monkeypatch.setattr(document_routes, "_validate_document_scope", lambda auth, doc, doc_id: None)
    monkeypatch.setattr(list_routes, "readable_projects", lambda auth: ["flowgate"])
    monkeypatch.setattr(auth_outbound, "readable_projects", lambda auth: ["flowgate"])
    monkeypatch.setattr(card_document_ports, "card_edit", lambda mode, doc: (doc, BODY, "readable"))
    app = env["client"].app
    app.include_router(list_routes.router)
    app.include_router(document_routes.router)
    return env["client"]


def _cards(env):
    """Two task cards in FB (numbers 1, 2) and a conversation document no card holds."""
    made = put_draft(env, FB, 0, [node("tmp_a"), node("tmp_b")])["key_map"]
    lines = _sql(env["db"], "SELECT node_key, slot, doc_id FROM graph_node_documents WHERE group_id = ? "
                            "ORDER BY node_key, slot", (FB,))
    assert {r["node_key"] for r in lines} == {made["tmp_a"], made["tmp_b"]}
    chat = _doc(FB, 90, "CH")
    return made["tmp_a"], made["tmp_b"], lines, chat


def _expected(a, b, line, titles=None):
    no = 1 if line["node_key"] == a else 2
    title = (titles or {}).get(line["node_key"], "T")             # the harness card label is its kind
    return {"card_ref": {"card_no": no, "local": f"#{no}", "short": f"F92-{no}", "module_ref": f"v02.F92-{no}",
                         "full": f"flowgate.v02.F92-{no}"},
            "card_name": f"F92-{no}({title})", "slot": line["slot"], "node_key": line["node_key"]}


# ── the lookup ───────────────────────────────────────────────────────────────

def test_every_card_line_document_answers_its_card(env):
    a, b, lines, chat = _cards(env)
    cards = document_cards.group_document_cards(FB)
    assert cards == {line["doc_id"]: _expected(a, b, line) for line in lines}
    assert chat not in cards
    for line in lines:                                             # one document: the same block
        assert document_cards.document_card(line["doc_id"], FB) == cards[line["doc_id"]]
        assert document_cards.document_card(line["doc_id"]) == cards[line["doc_id"]]   # its group read from it
    assert document_cards.document_card(chat) is None
    assert document_cards.document_card("flowgate.v02.0092.0999-T") is None
    assert document_cards.document_card(None) is None and document_cards.group_document_cards(None) == {}
    some = lines[0]["doc_id"]
    assert set(document_cards.group_document_cards(FB, [some, chat])) == {some}
    assert document_cards.group_document_cards(FB, []) == {}


def test_the_card_name_follows_the_card_title(env):
    a, b, lines, _chat = _cards(env)
    _sql(env["db"], "INSERT INTO graph_node_title_states (group_id, node_key, title, title_source, human_edited, "
                    "created_at, updated_at) VALUES (?, ?, ?, 'human', 1, 't', 't')", (FB, b, "Card number lists"))
    cards = document_cards.group_document_cards(FB)
    assert cards == {line["doc_id"]: _expected(a, b, line, {b: "Card number lists"}) for line in lines}
    assert document_cards.card_titles(FB, [a, b, "gn_gone"]) == {a: "T", b: "Card number lists", "gn_gone": "gn_gone"}


def test_a_flow_never_numbered_is_numbered_by_its_first_read(env):
    a, b, lines, _chat = _cards(env)
    _sql(env["db"], "DELETE FROM graph_card_numbers WHERE group_id = ?", (FB,))
    _sql(env["db"], "DELETE FROM graph_card_counters WHERE group_id = ?", (FB,))
    cards = document_cards.group_document_cards(FB)
    assert cards == {line["doc_id"]: _expected(a, b, line) for line in lines}


def test_a_card_without_a_number_keeps_its_node_key_and_slot(env, monkeypatch):
    from flowgate.flow.card.identity import card_numbers

    _a, _b, lines, _chat = _cards(env)
    monkeypatch.setattr(card_numbers, "numbers", lambda flow_id: {})
    monkeypatch.setattr(card_numbers, "ensure_flow", lambda flow_id: None)
    line = lines[0]
    assert document_cards.document_card(line["doc_id"], FB) == {
        "card_ref": None, "card_name": None, "slot": line["slot"], "node_key": line["node_key"]}


# ── the reads ────────────────────────────────────────────────────────────────

def test_the_group_list_carries_each_documents_card_in_both_paging_forms(env, routes):
    a, b, lines, chat = _cards(env)
    expected = {line["doc_id"]: _expected(a, b, line) for line in lines}
    res = routes.get(f"/api/v1/list/groups/{FB}/documents", headers=_h())
    assert res.status_code == 200, res.text
    items = {i["doc_id"]: i for i in res.json()["items"]}
    assert set(items) == set(expected) | {chat}
    assert all(items[d]["card"] == expected[d] for d in expected)
    assert "card" in items[chat] and items[chat]["card"] is None

    res = routes.get(f"/api/v1/list/groups/{FB}/documents", params={"before": chat}, headers=_h())
    assert res.status_code == 200, res.text
    items = {i["doc_id"]: i for i in res.json()["items"]}
    assert all(items[d]["card"] == expected[d] for d in expected) and items[chat]["card"] is None
    assert all(list(i).count("group_title") == 1 for i in res.json()["items"])


def test_the_list_looks_cards_up_once_per_page(env, routes, monkeypatch):
    _cards(env)
    calls = []
    real = document_cards.group_document_cards
    monkeypatch.setattr(document_cards, "group_document_cards",
                        lambda flow_id, doc_ids=None: calls.append((flow_id, list(doc_ids or []))) or real(flow_id, doc_ids))
    lines = []
    real_lines = document_cards._lines
    monkeypatch.setattr(document_cards, "_lines", lambda flow_id, doc_ids: lines.append(flow_id) or real_lines(flow_id, doc_ids))
    res = routes.get(f"/api/v1/list/groups/{FB}/documents", headers=_h())
    assert res.status_code == 200, res.text
    assert len(res.json()["items"]) >= 3
    assert len(calls) == 1 and calls[0][0] == FB and len(lines) == 1
    assert sorted(calls[0][1]) == sorted(i["doc_id"] for i in res.json()["items"])


def test_meta_and_outline_carry_the_card(env, routes):
    a, b, lines, chat = _cards(env)
    for line in lines:
        expected = _expected(a, b, line)
        for suffix in ("/meta", "/outline"):
            res = routes.get(f"/api/v1/document/{line['doc_id']}{suffix}", headers=_h())
            assert res.status_code == 200, res.text
            assert res.json()["card"] == expected
            res = routes.get(f"/api/v1/document/{line['doc_id']}{suffix}", headers=AI)
            assert res.status_code == 200, res.text
            assert res.json()["card"] == expected
    for suffix in ("/meta", "/outline"):
        for headers in (_h(), AI):                                 # an AI's slimmed read keeps the null card
            res = routes.get(f"/api/v1/document/{chat}{suffix}", headers=headers)
            assert res.status_code == 200, res.text
            assert "card" in res.json() and res.json()["card"] is None
