"""Fixed ``build_mention`` output: one golden world per case, masking and the comparison with stored hashes.

A world holds the literal project, Flow and documents a case is written for, and remembers every value that is
new on each run (token, probe, token id, review row id, question item id). Only those values are masked.

The stored data is ``tests/ai/prompt/fixed_mentions.json``: one line per case and locale with the length and
SHA-256 of the whole masked text and a short hash of every ``## `` section. A case that differs, or has no
stored line, fails; the terminal summary then shows the sections of the first changed case and, last, the new
line of every failed case (``fixed| ``). Take a line into the data file only after checking the difference.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from pathlib import Path

import pytest

from testkit import seed
from testkit.seed import account_identity, ai_prompt

LOCALES = ("ko", "en", "ja")
BASE_URL = "http://testserver/flowgate/api/v1/"
STORED = Path(__file__).resolve().parents[2] / "ai" / "prompt" / "fixed_mentions.json"
RECORD = "<!-- flowgate-terminal-task:v1 "
PLUGIN = "fixed-mention-report"
DETAIL_LINES = 80


class World:
    """The project ``golden`` with one Flow and the document a mention is written about."""

    def __init__(self, user: dict, parent_type: str):
        self.user = user
        self.project = seed.projects.create_project(user, project_id="golden", name="Golden")
        self.flow = seed.flows.create_flow(self.project, title="Golden flow")
        self.parent_type = parent_type
        self.doc = self.document(parent_type, 101, "Approve the plan")
        self.doc_id = self.doc["doc_id"]
        self.masks: list[tuple[str, str]] = []

    def args(self, **over) -> dict:
        """The arguments of ``build_mention`` for a new hand-off, changed by ``over``."""
        short = f"{self.parent_type}0101"
        base = dict(
            project="golden", module="none", group=self.flow["group_id"].rsplit(".", 1)[1],
            parent_type=self.parent_type, parent_doc_number=short, parent_title="Approve the plan",
            parent_doc_id=short, parent_canonical_doc_id=self.doc_id, group_id=self.flow["group_id"],
            head_type="TR", head_status="pending", scratch_dir="", raw_token="tok-mention", api_base_url=BASE_URL)
        return {**base, **over}

    def edit_args(self, **over) -> dict:
        """The arguments of ``build_mention`` for an edit of revision 3 of the document."""
        return self.args(**{"action_scope": "edit", "parent_revision_no": 3, "parent_content_state": "readable",
                            **over})

    def document(self, type_code: str, seq: int, title: str) -> dict:
        return seed.documents.create_document(self.flow, self.user, type_code=type_code, seq=seq, title=title,
                                              status="open")

    def head(self, head_type: str) -> None:
        """Make ``head_type`` the workflow head of the document: the stage a ``new`` token works on."""
        account_identity.workflow_head(self.doc, head_type)

    def cards(self) -> tuple[dict, dict]:
        """One card on the Flow: ``(node, {slot: doc_id of the card's line})``."""
        from flowgate.flow.card.identity import document_cards

        (node,) = seed.cards.add_cards(self.flow, self.user, ["Golden work"])
        found = document_cards.group_document_cards(self.flow["group_id"])
        held = {block["slot"]: doc_id for doc_id, block in found.items()}
        assert {"instruction", "report"} <= set(held), f"the card has no document lines: {found}"
        return node, held

    def conversations(self) -> tuple[str, str]:
        """A conversation with two turns and an empty one. The caller holds the ``clock`` fixture."""
        from flowgate.workspace.conversation.turns import turn

        talk, empty = (seed.conversations.create_conversation(self.flow, self.user, title=title)["doc_id"]
                       for title in ("Golden talk", "Golden silence"))
        for number, (name, body) in enumerate((("Alice", "hello there"), ("Bob", "general kenobi"))):
            actor = {"kind": "session", "user_id": self.user["user_id"], "user_name": name, "locale": "en"}
            turn.append_turn(doc_id=talk, actor=actor, body_raw=body, idempotency_key=f"golden-turn-{number}",
                             based_on_seq=number)
        return talk, empty

    def policy(self, *sections: str) -> dict:
        """Save the user's policy sections and return the token record that carries the user."""
        for name in sections:
            ai_prompt.write_policy(self.user, name, f"Golden {name} policy: keep it short.")
        return {"issued_to": self.user["user_id"]}

    def review(self, **fields) -> dict:
        """Store a review of revision 3 of the document."""
        findings = json.dumps([{"locus": "Totals", "note": "Golden stored finding."}])
        row = ai_prompt.add_review(self.doc, self.user, **{"revision_no": 3, "findings": findings,
                                                           "comment": "Golden review comment.", **fields})
        pattern = rf'(\\?"(?:printed_)?review_id\\?": ?|review_id=){row["id"]}(?!\d)'
        self.masks.append((pattern, r"\g<1><review>"))
        return row

    def questions(self) -> None:
        """One answered question and one open question with options on the document."""
        from flowgate.workspace.question import q
        from testkit import questions

        (answered,) = questions.ask(self.doc, self.user, "Which rounding mode applies to invoice totals?")
        questions.person_answers(self.doc, self.user, answered, "Round half to even.")
        open_question = {"body": "Who signs the release?", "options": [{"label": "Owner"}, {"label": "Reviewer"}]}
        added = q.add_questions(self.doc_id, [open_question], created_by=self.user["user_id"])
        for item_id in (answered, *added["added_item_ids"]):
            self.masks.append((rf"#{item_id}(?!\d)", "#<question>"))

    def token(self, action_scope: str) -> tuple[str, dict]:
        """A real worker token of the document: ``(raw token, stored record)``."""
        from flowgate.account.identity.tokens import service
        from flowgate.ai.source import encoding_probe

        issued = seed.tokens.issue_worker_token(self.doc, self.user, action_scope=action_scope)
        raw = issued["raw_token"]
        record = service.verify(raw)
        for value, label in ((raw, "<token>"), (encoding_probe.probe_for(record["token_id"]), "<probe>"),
                             (record["token_id"], "<token-id>")):
            self.masks.append((re.escape(value), label))
        return raw, record

    def build(self, args: dict) -> str:
        from flowgate.ai.prompt.mention import service

        return service.build_mention(**args)

    def masked(self, text: str) -> list[str]:
        """The masked text in sections. A card mention's work record is read and written out, indented, as the
        last section, so the whole record is compared and a difference in it can be read."""
        assert "\r" not in text
        body, _, line = text.rpartition("\n")
        assert line.startswith(RECORD), "the mention does not end with its work record"
        payload = line[len(RECORD):-len(" -->")]
        record = json.loads(payload)
        tail = []
        if "mention" in record:
            # Nothing is lost by reading the record: written again it is the same line.
            assert json.dumps(record, ensure_ascii=True, separators=(",", ":")) == payload
            body, tail = body + "\n", [json.dumps(record, ensure_ascii=False, indent=2)]
        else:
            body = text
        pieces = [body, *tail]
        for pattern, label in self.masks:
            pieces = [re.sub(pattern, label, piece) for piece in pieces]
        return [part for part in re.split(r"(?m)^(?=## )", pieces[0]) if part] + pieces[1:]


def _short(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def entry(sections: list[str]) -> dict:
    """The stored line of one text."""
    text = "".join(sections)
    return {"chars": len(text), "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "sections": [_short(part) for part in sections]}


class Report:
    """Collects the failed cases of a run and prints them at the end of the output."""

    def __init__(self):
        self.lines: list[str] = []
        self.detail: list[str] = []

    def compare(self, texts: dict[str, list[str]]) -> None:
        stored = json.loads(STORED.read_text(encoding="utf-8")) if STORED.is_file() else {}
        failed = []
        for key, sections in texts.items():
            new, old = entry(sections), stored.get(key)
            if old and (old["chars"], old["sha256"]) == (new["chars"], new["sha256"]):
                continue
            failed.append(key)
            self.lines.append(f"fixed| {json.dumps(key)}: {json.dumps(new)},")
            if old and not self.detail:
                self.detail = self._changed(key, old, new, sections)
        if failed:
            pytest.fail(f"mention differs from the stored one or has no stored line: {', '.join(failed)}",
                        pytrace=False)

    @staticmethod
    def _changed(key: str, old: dict, new: dict, sections: list[str]) -> list[str]:
        lines = [f"first changed case {key}: {old['chars']} -> {new['chars']} characters"]
        matcher = difflib.SequenceMatcher(a=old["sections"], b=new["sections"], autojunk=False)
        for tag, old_from, old_to, new_from, new_to in matcher.get_opcodes():
            if tag == "equal":
                continue
            lines.append(f"--- {tag}: stored sections {old_from + 1}..{old_to}, new sections {new_from + 1}..{new_to}")
            for part in sections[new_from:new_to]:
                lines.extend(part.splitlines())
        if len(lines) > DETAIL_LINES:
            lines = lines[:DETAIL_LINES] + [f"... {len(lines) - DETAIL_LINES} more lines"]
        return lines

    def pytest_terminal_summary(self, terminalreporter):
        if not self.lines:
            return
        terminalreporter.write_sep("=", "fixed mentions")
        for line in (*self.detail, *self.lines):
            terminalreporter.write_line(line)


@pytest.fixture
def golden_world(admin_user, storage_root):
    """``golden_world(parent_type="T")``: the world of one case (one per test)."""
    return lambda parent_type="T": World(admin_user, parent_type)


@pytest.fixture
def fixed_mentions(pytestconfig):
    """Compares ``{key: sections}`` with the stored lines."""
    report = pytestconfig.pluginmanager.get_plugin(PLUGIN)
    if report is None:
        report = Report()
        pytestconfig.pluginmanager.register(report, PLUGIN)
    return report.compare
