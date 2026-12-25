"""New document registration (``POST /api/v1/inbox``, ``action: "new"``): requests, faults and stand-ins.

    registration.register("TR")                      # registers a report after the Flow's root, answers the 201 body
    issued, body = registration.case(doubles, "reader", "unknown_type")   # a request with two faults
    registration.state(issued)                       # what a refusal must leave as it was
    doubles.fail("numbering")                        # one collaborator raises
    doubles.order()                                  # the steps after the checks, in the order they first ran

A stand-in replaces an attribute of the module that owns it, or the handler of a port, never a name inside the inbox
package: the tests hold wherever the registration code lives.
"""
from __future__ import annotations

import importlib
import json
from contextlib import contextmanager

import pytest

from testkit import seed
from testkit.seed import delivery_report, flow_workflow

COMMIT = "test(login): cover the login"
MEMO = "# Login memo\n\nThe login was checked.\n"
REPORT = "# Login report\n\nThe login works.\n\n## Changed Files\n- README.md\n"
LONG = "# Login findings\n\n" + "".join(f"Finding {number} describes one login step.\n" for number in range(50))
CONTENT = {"TR": REPORT, "TS": flow_workflow.SPEC_TS}


class Registration:
    """A Flow with a requirement root, and the requests that register new documents after that root."""

    def __init__(self, flow: dict, owner: dict, api_client, git_remote):
        self._clients, self._remotes = api_client, git_remote
        self.owner = owner
        self.worktree = None
        self._use(flow)

    def _use(self, flow: dict) -> None:
        self.flow = flow
        self.root = seed.documents.create_document(flow, self.owner, type_code="R", title="Requirement",
                                                   status="open")

    @property
    def group_id(self) -> str:
        return self.flow["group_id"]

    def use_git(self) -> None:
        """Move to a Flow of a new Git project, with a real worktree."""
        project = seed.projects.create_project(self.owner)
        checkout = flow_workflow.connect_git(project, self._remotes("main"))
        self._use(seed.flows.create_flow(project))
        self.worktree = flow_workflow.start_worktree(project, self.flow, checkout)

    def beside(self, project: dict | None = None) -> "Registration":
        """The same owner in another Flow of the same project (or of ``project``)."""
        flow = seed.flows.create_flow(project or {"project_id": self.flow["project_id"]})
        return Registration(flow, self.owner, self._clients, self._remotes)

    def token(self, **options) -> dict:
        """A new-document token bound to the root; ``options`` replace or add token fields."""
        from flowgate.account.identity.tokens import service
        return service.issue(**{"project": self.flow["project_id"], "group_id": self.group_id, "action_scope": "new",
                                "doc_ref": self.root["doc_id"], "issued_to": self.owner["user_id"],
                                "continuation_locale": "en", **options})

    def body(self, doc_type: str | None = "M", **fields) -> dict:
        """The request body for ``doc_type``; a field given as ``None`` is left out."""
        body = {"action": "new", "project": self.flow["project_id"], "module": self.flow.get("module") or "none",
                "group_name": self.group_id, "prev_doc_id": self.root["doc_id"], "doc_type": doc_type,
                "content": CONTENT.get(doc_type, MEMO), "commit_message": COMMIT if doc_type == "TR" else None}
        body.update(fields)
        return {name: value for name, value in body.items() if value is not None}

    def post(self, issued: dict, body: dict):
        return self._clients(token=issued["raw_token"]).post("/api/v1/inbox", json=body)

    def register(self, doc_type: str = "M", *, issued: dict | None = None, **fields) -> dict:
        response = self.post(issued or self.token(), self.body(doc_type, **fields))
        assert response.status_code == 201, response.text
        return response.json()

    def case(self, doubles: "Doubles", *faults: str) -> tuple[dict, dict]:
        """``(token, body)`` of a request carrying every fault; where two set the same field the first one wins."""
        token, body = {}, {}
        for name in faults:
            found = FAULTS[name](self, doubles) or {}
            token = {**found.pop("token", {}), **token}
            body = {**found, **body}
        issued = self.token(**token)
        return issued, self.body(**{name: value(issued) if callable(value) else value for name, value in body.items()})

    def each(self, doubles: "Doubles", cases):
        """``(case, registration, token, body)`` for each tuple of faults; stand-ins and Flow changes end with it."""
        for case in cases:
            with doubles.for_one_case():
                own = self.beside() if CHANGES_THE_FLOW & set(case) else self
                yield (case, own, *own.case(doubles, *case))

    def plan(self, *types: str, filled: int = 0) -> list[dict]:
        """Decide the steps of the root's workflow; the first ``filled`` ones already have an approved result."""
        from flowgate.flow.workflow.repository import workflow_sequences as sequences
        sequences.insert_sequence(self.root["doc_id"])
        sequence = sequences.get_sequence_by_doc_id(self.root["doc_id"])
        for number, code in enumerate(types, start=1):
            sequences.insert_sequence_item(sequence["id"], number, code, f"Step {code}", "R", number)
        results = []
        for item in sequences.get_sequence_items(sequence["id"])[:filled]:
            result = flow_workflow.filed_document(self.flow, self.owner, type_code=item["type"],
                                                  doc_review_status="approved")
            sequences.set_item_result_doc_id(item["id"], result["doc_id"])
            results.append(result)
        return results

    def slots(self) -> list[str | None]:
        """The result document of each step, in step order."""
        from flowgate.flow.workflow.repository import workflow_sequences as sequences
        sequence = sequences.get_sequence_by_doc_id(self.root["doc_id"])
        return [item["result_doc_id"] for item in sequences.get_sequence_items(sequence["id"])]

    def proposal(self) -> str:
        """A valid TR2 body whose instruction is the approved first step of the plan it makes (T2, TR2)."""
        instruction = self.plan("T2", "TR2", filled=1)[0]
        return json.dumps({**delivery_report.tr2_body(self.flow), "source_t2_doc_id": instruction["doc_id"]})

    def collapsed_header(self, target: str) -> tuple[str, str]:
        """A next-document section whose header arrived on one line, and the same section with its lines restored."""
        fields = ["next_type: T", "next_type_detail: Work order", f"project: {self.flow['project_id']}", "module: none",
                  f"group: {self.group_id}", "title: Login", f"target_id: {target}"]
        heading = "\n## Instruction to include next document header\n\n"
        return heading + " ".join(fields) + "\n", heading + "\n".join(fields) + "\n"

    def design(self, type_code: str = "D") -> str:
        """A design body with every section the active template asks for."""
        from flowgate.workspace.project.templates import provision

        template = provision.resolve_active_template(self.flow["project_id"], type_code, "en")
        sections = provision.required_document_headings(template["content"])
        return "# Login design\n\n" + "\n".join(f"## {name}\n\nDecided.\n" for name in sections)

    def next_code(self, type_code: str) -> str:
        """The document id the next registration gets."""
        from flowgate.workspace.document.repository import documents
        return f"{self.group_id}.{documents.get_group_max_seq(self.group_id) + 1:04d}-{type_code}"

    def token_row(self, issued: dict) -> dict:
        from flowgate.account.identity.repository import tokens
        return tokens.get_by_id(issued["token_id"])

    def state(self, issued: dict) -> dict:
        """Numbers taken, documents, document files and the token's use: a refusal changes none of them."""
        from flowgate.infra.db.connection import get_store
        from flowgate.infra.storage import paths
        numbers = get_store()._fetch_all("SELECT last_seq FROM id_counter WHERE group_seq = ?", [self.group_id])
        rows = get_store()._fetch_all("SELECT doc_id FROM documents WHERE group_id = ?", [self.group_id])
        return {"numbers": sorted(row["last_seq"] for row in numbers), "documents": sorted(r["doc_id"] for r in rows),
                "files": sorted(str(path) for path in paths.get_storage_root().rglob("*_document.*")),
                "consumed_at": self.token_row(issued)["consumed_at"]}

    def actions(self, code: str) -> list[dict]:
        """The Flow's recorded actions of ``code``."""
        from flowgate.infra.db.connection import get_store
        rows = get_store()._fetch_all("SELECT metadata FROM workflow_events WHERE group_id = ? ORDER BY id",
                                      [self.group_id])
        found = [json.loads(row["metadata"]) for row in rows if row["metadata"]]
        return [entry for entry in found if entry.get("action_code") == code]


def stored(doc_id: str) -> dict:
    """The stored row with ``meta`` parsed (``{}`` when there is none)."""
    row = flow_workflow.stored_document(doc_id)
    return {**row, "meta": json.loads(row["meta"]) if row.get("meta") else {}}


def questions_of(doc_id: str) -> list[dict]:
    from flowgate.workspace.question.repository import question_items

    return question_items.list_by_doc(doc_id)


# ── faults: what each one changes in the request, the token or the Flow ──────

def _unbound(registration, _doubles):
    other = seed.documents.create_document(registration.flow, registration.owner, type_code="R", status="open")
    return {"token": {"doc_ref": other["doc_id"]}}


def _reader(registration, _doubles):
    project_id = registration.flow["project_id"]
    user = seed.users.create_user(role_id="role_viewer",
                                  project_roles=[{"project_id": project_id, "role_id": "role_viewer"}])
    return {"token": {"issued_to": user["user_id"]}}


def _missing_previous(registration, _doubles):
    ghost = f"{registration.group_id}.9999-N"
    return {"prev_doc_id": ghost, "token": {"doc_ref": ghost}}


def _foreign_group(registration, _doubles):
    other = registration.beside(seed.projects.create_project(registration.owner))
    return {"group_name": other.group_id, "prev_doc_id": other.root["doc_id"],
            "token": {"group_id": other.group_id, "doc_ref": other.root["doc_id"]}}


def _copied(registration, _doubles):
    other = registration.beside()
    other.post(other.token(), other.body(content=LONG))     # refused itself when an earlier case left the copy
    return {"content": LONG}


def _outside_path(registration, _doubles):
    registration.use_git()
    return {"doc_type": "TR", "content": REPORT.replace("README.md", "../secrets.txt")}


def _out_of_turn(registration, _doubles):
    registration.plan("N", "NR")
    return {"doc_type": "NR"}


def _changes(**fields):
    return lambda _registration, _doubles: dict(fields)


FAULTS = {
    "missing_field": _changes(module=None),
    "two_bodies": _changes(doc_path="/nowhere/body.md"),
    "no_body": _changes(content=None),
    "retired_work_plan": _changes(doc_type="WP"),
    "bad_group_id": _changes(group_name="not a group"),
    "bad_previous_id": _changes(prev_doc_id="not a document"),
    "unbound_token": _unbound,
    "scenario_of_test_card": lambda _registration, doubles: doubles.test_card() or {"doc_type": "TS"},
    "used_result_slot": lambda _registration, doubles: doubles.used_result_slot(),
    "reader": _reader,
    "unknown_type": _changes(doc_type="ZZ"),
    "missing_previous": _missing_previous,
    "group_of_other_project": _foreign_group,
    "disposed_group": lambda registration, _doubles: flow_workflow.dispose(registration.flow),
    "path_outside_scratch": _changes(content=None, doc_path="/nowhere/body.md"),
    "missing_file": _changes(content=None, doc_path=lambda issued: f"{issued['scratch_dir']}/absent.md"),
    "open_frontmatter": _changes(content="---\ntitle: Login\n\n# Login\n"),
    "foreign_frontmatter": _changes(content="---\nproject: elsewhere\n---\n# Login\n"),
    "failing_frontmatter_check": lambda _registration, doubles: doubles.fail("frontmatter_check")
    or {"content": "---\ntitle: Login\n---\n# Login\n"},
    "design_outline": _changes(doc_type="D", content=LONG),
    "failing_design_template": lambda _registration, doubles: doubles.fail("design_template") or {"doc_type": "D"},
    "scenario_without_case": _changes(doc_type="TS", content=LONG),
    "unreadable_proposal": _changes(doc_type="TR2", content=LONG),
    "unpaired_proposal": lambda registration, _doubles: {
        "doc_type": "TR2", "content": json.dumps(delivery_report.tr2_body(registration.flow))},
    "copied_body": _copied,
    "no_commit_message": lambda _registration, _doubles: {"doc_type": "TR", "commit_message": ""},
    "path_outside_repository": _outside_path,
    "server_assembled": _changes(doc_type="TSR"),
    "out_of_turn": _out_of_turn,
    "type_of_other_card": lambda _registration, doubles: doubles.card_writes("DB") or {"doc_type": "NR"},
    "damaged_text": _changes(content="# Login\n\nDamaged \ufffd text.\n"),
}
# These faults need a Flow of their own when several cases share one test.
CHANGES_THE_FLOW = {"disposed_group", "path_outside_repository", "out_of_turn"}


# ── stand-ins ──

POINTS = {
    "frontmatter_check": ("flowgate.workspace.document.core.header_lint", "frontmatter_parse_is_ambiguous"),
    "design_template": ("flowgate.workspace.project.templates.provision", "validate_design_document_structure"),
    "duplicate_lookup": ("flowgate.workspace.document.repository.documents", "find_by_content_fingerprint"),
    "scope_check": ("flowgate.delivery.report.commit.scope", "evaluate"),
    "numbering": ("flowgate.workspace.project.numbering.service", "reserve_document"),
    "document_row": ("flowgate.workspace.document.repository.documents", "create"),
    "questions": ("flowgate.workspace.question.q", "add_questions"),
    "result_link": ("flowgate.flow.workflow.repository.workflow_sequences", "claim_item_result_doc_id"),
    "proposal_store": ("flowgate.delivery.report.tr2.service", "create"),
    "next_step": ("flowgate.flow.workflow.decision.service", "advance_workflow"),
}


class Doubles:
    """Stand-ins for the collaborators of a registration; each lasts until the end of the test."""

    def __init__(self, patch):
        self._patch = patch

    @contextmanager
    def for_one_case(self):
        """Stand-ins made inside the block end with it."""
        outer = self._patch
        with pytest.MonkeyPatch.context() as self._patch:
            yield
        self._patch = outer

    def fail(self, point: str, error: Exception | None = None) -> None:
        """The collaborator ``point`` raises ``error`` (a ``RuntimeError`` by default) whenever it is called."""
        module, attribute = POINTS[point]

        def broken(*_args, **_kwargs):
            raise error or RuntimeError(f"{point} is broken")

        self._patch.setattr(importlib.import_module(module), attribute, broken)

    def test_card(self) -> None:
        """The token's card keeps its scenario in the scenario tables."""
        from flowgate.shared import ai_run_ports
        self._patch.setitem(ai_run_ports._handlers, ai_run_ports.NEW_SCENARIO_REFUSAL,
                            lambda _token: {"card_scenario": "login-scenario"})

    def used_result_slot(self) -> None:
        """The token's card already holds a report, so its token has to be issued again."""
        from flowgate.flow.card.document_edit.errors import GraphApiError
        from flowgate.flow.graph.engine.run import result_slot_binding

        def refuse(_token):
            raise GraphApiError(409, "result_slot_token_upgrade_required", {"reason": "reissue_bound_edit_token"})

        self._patch.setattr(result_slot_binding, "reject_legacy_new", refuse)

    def card_writes(self, type_code: str) -> None:
        """The token belongs to a card whose document type is ``type_code``."""
        from flowgate.ai.invoke import worker_step_type_hooks as hooks

        self._patch.setitem(hooks._handlers, hooks.TOKEN_STEP_TYPE, lambda _token: type_code)

    def proposals_in_use(self) -> None:
        """TR2 proposals are not retired."""
        from flowgate.delivery.report.tr2 import retirement

        self._patch.setattr(retirement, "is_retired", lambda: False)

    def engine_run(self) -> list[dict]:
        """The AI engine runs the Flow; returns the next steps it was asked to start."""
        from flowgate.ai.invoke import service

        asked: list[dict] = []
        self._patch.setattr(service, "has_active_run", lambda _group_id: True)
        self._patch.setattr(service, "request_auto_resume", lambda _group_id, payload: asked.append(payload))
        return asked

    def card_titles(self, *, broken: bool = False) -> list[tuple]:
        """The calls the card title port receives (``broken``: its handler also raises)."""
        from flowgate.flow.card.identity import node_title_hooks as hooks

        calls: list[tuple] = []

        def handler(*args):
            calls.append(args)
            if broken:
                raise RuntimeError("the card title failed")

        self._patch.setitem(hooks._handlers, hooks.AFTER_REGISTRATION, handler)
        return calls

    def order(self) -> list[str]:
        """The steps after the checks, each noted when it first runs."""
        from flowgate.account.identity.tokens import service as tokens
        from flowgate.flow.card.identity import node_title_hooks as hooks
        from flowgate.flow.graph.engine import v01_contact
        from flowgate.flow.workflow.decision import service as decision
        from flowgate.flow.workflow.repository import workflow_sequences
        from flowgate.infra.events import publisher
        from flowgate.workspace.document.repository import documents

        steps: list[str] = []

        def note(step):
            if step not in steps:
                steps.append(step)

        def watch(module, attribute, step, when=lambda *_args, **_kwargs: True):
            original = getattr(module, attribute)

            def watched(*args, **kwargs):
                if when(*args, **kwargs):
                    note(step)
                return original(*args, **kwargs)

            self._patch.setattr(module, attribute, watched)

        watch(documents, "create", "document_row")
        watch(workflow_sequences, "claim_item_result_doc_id", "workflow_result")
        watch(v01_contact, "after_document_event", "card_result", lambda kind, *_args: kind == "inbox_registered")
        watch(tokens, "consume", "token_consumed")
        watch(publisher, "publish_event", "screen_event", lambda event: event.event_type == "file_explorer_refresh")
        watch(decision, "advance_workflow", "next_step")
        self._patch.setitem(hooks._handlers, hooks.AFTER_REGISTRATION, lambda *_args: note("card_title"))
        return steps


@pytest.fixture
def registration(flow, admin_user, api_client, storage_root, git_remote) -> Registration:
    return Registration(flow, admin_user, api_client, git_remote)


@pytest.fixture
def doubles(monkeypatch) -> Doubles:
    return Doubles(monkeypatch)
