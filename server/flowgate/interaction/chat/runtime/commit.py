"""Chat commit point: a chat that changes source leaves a commit.

A card commits its work (``commit_result`` / the TR commit point). A chat used to change
the group worktree and stop there: nothing committed the files, the next card merge
refused the dirty worktree (``group_worktree_dirty``) and the work only reached Git
through the confirm card's absorb commit under a generic subject.

The rule, for a group whose project has Git. The person is never asked for
anything -- the chat stays a chat:

1. The AI names the commit message. A chat AI that changed source sends
   ``commit_message`` with its reply turn (the worker turn route, or the API worker's
   ``send_chat_reply`` tool); :func:`receive_message` reads it once per request and
   :func:`record_message` keeps it on the live run. A person who
   wrote a commit message style gets the AI's message as it was written, its lines included.
   this is enforced, not asked. An edit-mode chat reply that
   arrives without a message while the worktree holds changes the run end would commit
   is refused (422 ``commit_message_required``, :func:`message_required_paths`), dry runs
   included. The AI resends with a message; nothing is registered meanwhile. A message in the
   person's style that holds a control character is refused the same way
   (422 ``invalid_commit_message``, :func:`message_problem`).
2. When an edit-mode chat run ends (its token held ``source_access=read_write``),
   FlowGate commits the group worktree (:func:`commit_on_finalize`) with that message.
   Without one (a change made after the reply, say), FlowGate writes a plain subject from
   the group type and the file count. Changes left uncommitted from before (an earlier
   failed commit, an edit outside the chat) go into the same commit -- a commit is of the
   worktree, as a card's is.
3. The outcome is written into the conversation as a FlowGate turn (participant ``system:flowgate``):
   the SHA, subject and files of a commit, or why the commit failed and which files are
   still uncommitted. A failed commit never blocks the next chat; the next edit-mode
   chat's end commits the leftover changes. New files the tool-debris rule keeps out of
   the commit are named in the same turn with their reason -- also when they were the
   only change, so a file is never left behind without a word.
4. A commit that ended a card's conflicted merge closes that conflict at once
   (:func:`_settle_card_merge`), so the card goes on without waiting for the periodic sweep.

5. At the edge level high, a call without [allow this time] that changed nothing through the
   server commits nothing while a step is missing (``edge.guard.commit_refusal``): the same
   turn names the files left, and they stay as they are.

A read-mode chat cannot change source, so its end commits nothing and says nothing. A
run that left nothing at all says nothing either. A group without Git (project Git off,
no managed worktree) is outside the rule. Nothing here ever raises into the run.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from flowgate.shared import ai_run_ports, commit_style

logger = logging.getLogger(__name__)

# Paths named on the run and in the turn; the count is always exact.
PENDING_LIST_MAX = 20
TURN_FILES_MAX = 10
# Skips that mean "there was nothing to commit" -- no turn for them unless debris was kept out.
_NOTHING_TO_COMMIT = ("no_changes", "artifacts_only")
# The run left only files the tool-debris rule keeps out of a commit.
EXCLUDED_ONLY = "excluded_only"
# The edge level high: a step was missing and the server let the call change nothing.
STEP_MISSING = "chat_edge_step_missing"
# The reply refusal (rule 1).
MESSAGE_REQUIRED_CODE = "commit_message_required"
MESSAGE_INVALID_CODE = "invalid_commit_message"

SYSTEM_DISPLAY_NAME = "FlowGate"

_STRINGS = {
    "ko": {
        "committed": "채팅 작업을 커밋했습니다: `{commit}` {subject} (파일 {n}개)",
        "fallback": "AI가 커밋 메시지를 보내지 않아 FlowGate가 만든 메시지로 커밋했습니다.",
        "failed": "자동 커밋에 실패했습니다 (`{reason}`). 커밋되지 않은 변경 {n}개가 남아 있습니다.",
        "failed_plain": "자동 커밋에 실패했습니다 (`{reason}`).",
        "step_missing": "「강」에서 빠진 단계가 있어 커밋하지 않았습니다. 커밋되지 않은 변경 {n}개가 남아 있습니다.",
        "retry": "다음 편집 모드 채팅이 끝날 때 다시 커밋합니다.",
        "more": "외 {n}개",
        "excluded_only": "커밋할 작업 파일이 없어 커밋하지 않았습니다. 새 파일 {n}개가 도구 찌꺼기 규칙에 걸려 커밋에서 빠졌습니다.",
        "excluded": "새 파일 {n}개는 도구 찌꺼기 규칙에 걸려 커밋에서 빠졌습니다.",
        "excluded_hint": "작업 결과인 파일이면 FlowGate의 제외 규칙을 고쳐야 커밋됩니다. 찌꺼기라면 `.gitignore`에 넣으면 더 나오지 않습니다.",
    },
    "en": {
        "committed": "Committed the chat's changes: `{commit}` {subject} ({n} file(s))",
        "fallback": "The AI sent no commit message, so FlowGate wrote one.",
        "failed": "The automatic commit failed (`{reason}`). {n} uncommitted change(s) remain.",
        "failed_plain": "The automatic commit failed (`{reason}`).",
        "step_missing": "Not committed: a step is missing at the level \"High\". {n} uncommitted change(s) remain.",
        "retry": "The end of the next edit-mode chat commits them again.",
        "more": "{n} more",
        "excluded_only": "Nothing was committed: no work files changed. {n} new file(s) matched the tool-debris rule and were kept out of the commit.",
        "excluded": "{n} new file(s) matched the tool-debris rule and were kept out of the commit.",
        "excluded_hint": "If one is work, FlowGate's exclusion rule needs fixing before it can be committed. If it is debris, add it to `.gitignore` and it stops showing.",
    },
    "ja": {
        "committed": "チャットの変更をコミットしました: `{commit}` {subject}（{n} ファイル）",
        "fallback": "AI がコミットメッセージを送らなかったため、FlowGate が作成したメッセージでコミットしました。",
        "failed": "自動コミットに失敗しました（`{reason}`）。未コミットの変更が {n} 件残っています。",
        "failed_plain": "自動コミットに失敗しました（`{reason}`）。",
        "step_missing": "「強」で抜けている段階があるため、コミットしませんでした。未コミットの変更が {n} 件残っています。",
        "retry": "次の編集モードのチャットが終わるときに再度コミットします。",
        "more": "ほか {n} 件",
        "excluded_only": "作業ファイルの変更がないためコミットしませんでした。新しいファイル {n} 件がツール残骸ルールに該当し、コミットから除外されました。",
        "excluded": "新しいファイル {n} 件はツール残骸ルールに該当し、コミットから除外されました。",
        "excluded_hint": "作業結果のファイルなら FlowGate の除外ルールを直さないとコミットされません。残骸なら `.gitignore` に入れると表示されなくなります。",
    },
}


def _gs():
    from flowgate.delivery.gate.merge import review as git_service
    return git_service


# -- the message ---------------------------------------------------------------

def normalize_message(raw: Optional[str]) -> Optional[str]:
    """One line, whitespace collapsed, cut to a commit subject; None when nothing is left.

    Cut rather than refused: a reply turn is never lost over its commit message."""
    if not isinstance(raw, str):
        return None
    gs = _gs()
    text = gs.normalize_subject(raw)
    return text[:gs.COMMIT_SUBJECT_MAX].rstrip() or None


@dataclass(frozen=True)
class ReceivedMessage:
    """The commit message of one reply request and the style (``""``: the default format) it was read by.

    ``problem``: why the message is not taken (``commit_style.CONTROL_CHARACTER``); ``text`` is None then."""

    text: Optional[str]
    style: str
    problem: Optional[str] = None

    @property
    def styled(self) -> bool:
        return bool(self.style)


def receive_message(token: Optional[dict], raw: Optional[str]) -> ReceivedMessage:
    """What the call of ``token`` sent, by the style its person has now. With a style the lines stay as they are; a
    long one is cut like the other one, one with a control character is not taken (``problem``).

    Read once per request: the check before the reply is stored and the record after it get the same answer, whatever
    the person changes in between."""
    style = ai_run_ports.chat_commit_style((token or {}).get("issued_to"))
    if not style:
        return ReceivedMessage(normalize_message(raw), "")
    if commit_style.has_control(raw):
        return ReceivedMessage(None, style, commit_style.CONTROL_CHARACTER)
    return ReceivedMessage((commit_style.fit(raw) or None) if isinstance(raw, str) else None, style)


def commit_subject(group_id: str, message: str) -> str:
    """The AI's words as the subject. A message that is not ``type(scope): summary`` yet
    gets the group's conventional type in front, the way a TR draft does."""
    gs = _gs()
    if gs.is_conventional_subject(message):
        return message
    return gs.conventional_subject(_commit_type(group_id), message)[:gs.COMMIT_SUBJECT_MAX]


def fallback_subject(group_id: str, file_count: int) -> str:
    """The subject when the AI named none, e.g. ``fix(chat): update 3 files``; without a
    known count (the tree could not be listed) ``fix(chat): update files``."""
    if file_count <= 0:
        return f"{_commit_type(group_id)}(chat): update files"
    noun = "file" if file_count == 1 else "files"
    return f"{_commit_type(group_id)}(chat): update {file_count} {noun}"


def _commit_type(group_id: str) -> str:
    try:
        return _gs().derive_commit_type(group_id) or "chore"
    except Exception:
        return "chore"


def record_message(token: dict, received: ReceivedMessage) -> Optional[str]:
    """Rule 1: keep the commit message a chat AI sent with its reply on its live run.

    Only a chat token that may change source (``source_access=read_write``) and is bound
    to a live run records one; anything else is ignored. Returns what was recorded."""
    message = received.text
    if message is None or not token or token.get("action_scope") != "chat":
        return None
    if token.get("source_access") != "read_write":
        return None
    run_id = token.get("ai_run_id")
    if not run_id:
        return None
    try:
        from flowgate.ai.invoke.engine import runtime
        run = runtime.get_run_record(str(run_id))
    except Exception:
        logger.warning("chat commit: run lookup failed for %s", run_id, exc_info=True)
        return None
    if run is None or run.get("status") == "finished":
        return None
    # How it is committed is settled here: a setting changed before the run end changes nothing about it.
    run["chat_commit_message"], run["chat_commit_styled"] = message, received.styled
    return message


# -- the worktree --------------------------------------------------------------

def group_worktree(group_id: str) -> Optional[Path]:
    """The group's managed worktree when its project has Git, else None.

    The same gates ``create_tr_commit`` passes before it commits."""
    gs = _gs()
    project_id = gs._project_of_group(group_id)
    if not project_id:
        return None
    cfg = gs.db_git.get_config(project_id)
    if cfg is None or not cfg.get("enabled") or not gs.git_available():
        return None
    state = gs.db_git.get_state(group_id)
    if state is None or not state.get("worktree_registered") or not state.get("branch"):
        return None
    project_name = gs._project_name(project_id)
    if not project_name:
        return None
    root = gs.src_root(project_name, state["branch"])
    return root if root.is_dir() else None


def pending_paths(root: Path) -> list[str]:
    """Uncommitted paths a commit of ``root`` would take: tracked changes (deletions too)
    and new files outside the tool-debris rule. Ignored files never count."""
    return _listed_split(root)[0]


def _listed_split(root: Path) -> tuple[list[str], list[str]]:
    """``(pending, excluded)`` of ``root`` from separate queries (``status -uno`` and
    ``ls-files --others``): the way the tree was listed before :func:`read_status`."""
    from flowgate.ai.source import path_exclusion_rules
    gs = _gs()
    tracked = gs._dirty_files(root, include_untracked=False)
    kept, artifacts = path_exclusion_rules.partition_paths(gs._worktree_untracked_paths(root))
    return sorted(set(tracked) | set(kept)), sorted(artifacts)


def read_status(root: Path) -> Optional[tuple[list[str], list[str]]]:
    """``(tracked, untracked)`` from one ``git status -z --untracked-files=all`` of ``root``:
    changed tracked paths (deletions, rename targets) and untracked, non-ignored files
    (what ``git ls-files --others --exclude-standard`` lists). None when git failed."""
    try:
        proc = _gs()._run_git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], cwd=root)
    except Exception:
        logger.warning("chat commit: git status failed in %s", root, exc_info=True)
        return None
    if proc.returncode != 0:
        return None
    tracked: set[str] = set()
    untracked: set[str] = set()
    records = (proc.stdout or "").split("\0")
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if len(record) < 4:
            continue
        code, path = record[:2], record[3:]
        if code == "??":
            untracked.add(path)
        elif code != "!!":
            tracked.add(path)
            if "R" in code or "C" in code:
                index += 1  # the source path follows
    return sorted(tracked), sorted(untracked)


def _split_status(status: tuple[list[str], list[str]]) -> tuple[list[str], list[str]]:
    """``(pending, excluded)`` of a :func:`read_status` result, as pending_paths / excluded_paths.

    Only for a status git gave: a failed one (None) is not "no change" (see commit_on_finalize)."""
    from flowgate.ai.source import path_exclusion_rules
    tracked, untracked = status
    kept, artifacts = path_exclusion_rules.partition_paths(untracked)
    return sorted(set(tracked) | set(kept)), sorted(artifacts)


def _same_tree(run: dict, root: Path) -> bool:
    source_root = run.get("source_root")
    try:
        return bool(source_root) and Path(source_root).resolve() == Path(root).resolve()
    except OSError:
        return False


def excluded_paths(root: Path) -> list[str]:
    """New files in ``root`` the tool-debris rule keeps out of a commit (sorted)."""
    from flowgate.ai.source import path_exclusion_rules
    _kept, artifacts = path_exclusion_rules.partition_paths(_gs()._worktree_untracked_paths(root))
    return sorted(artifacts)


def _may_name_a_commit(token: Optional[dict]) -> bool:
    """The commit message of this call counts: an edit-mode chat token."""
    return bool(token) and token.get("action_scope") == "chat" and token.get("source_access") == "read_write"


def message_problem(token: Optional[dict], received: ReceivedMessage) -> Optional[str]:
    """Why the commit message this reply sent makes it a refusal, or None. Where the message is ignored, so is this."""
    return received.problem if _may_name_a_commit(token) else None


def message_required_paths(token: Optional[dict], received: ReceivedMessage) -> list[str]:
    """Rule 1 enforced: the paths that make this reply's missing commit message a refusal.

    Empty -- the reply goes through -- when a message was sent, when the token is not an
    edit-mode chat token, when the group has no Git, or when the run end would commit
    nothing. Git trouble never refuses a reply (empty, logged): the run end still
    commits with a plain subject and says so."""
    if received.text is not None or not _may_name_a_commit(token):
        return []
    group_id = token.get("group_id")
    if not group_id:
        return []
    try:
        root = group_worktree(str(group_id))
        return pending_paths(root) if root is not None else []
    except Exception:
        logger.warning("chat commit: pending check failed for %s", group_id, exc_info=True)
        return []


def run_may_write(run: dict) -> bool:
    """Was this chat run an edit-mode one? Read from its token row, not a stashed value."""
    token_id = run.get("token_id")
    if not token_id:
        return False
    from flowgate.account.identity.repository import tokens as db_tokens
    token = db_tokens.get_by_id(token_id)
    return bool(token) and token.get("source_access") == "read_write"


# -- the run end ---------------------------------------------------------------

def commit_on_finalize(run: dict) -> Optional[dict]:
    """Rules 2 and 3: commit the worktree when an edit-mode chat run ends, then say so.

    Records ``run["chat_commit"]`` and returns it; None when the rule does not apply or
    the run left nothing at all (no change, no file kept out). Never raises."""
    if run.get("action_scope") != "chat" or not run.get("group_id"):
        return None
    group_id = run["group_id"]
    try:
        if not run_may_write(run):
            return None
        root = group_worktree(group_id)
        if root is None:
            return None
        from flowgate.ai.invoke.engine import finalize_steps
        same_tree = _same_tree(run, root)
        if not same_tree:
            finalize_steps.record_deferred_source(run)  # before anything is committed
        message = run.get("chat_commit_message")
        source = "ai" if message else "fallback"
        styled = bool(run.get("chat_commit_styled"))

        def subject_for(pending: list[str]) -> str:
            if message and styled:
                return message
            return commit_subject(group_id, message) if message else fallback_subject(group_id, len(pending))

        taken: dict = {}

        def take_status(tree: Path) -> tuple[list[str], list[str]]:
            # The one worktree query of this run end; the run's commands are closed.
            status = read_status(tree)
            if same_tree:
                # None: the spill is measured there the earlier way.
                finalize_steps.record_deferred_source(run, status)
            taken["status"] = status
            if status is None:
                # git status failed. That is not "no change": list the tree the earlier way
                # (status -uno + ls-files) so real edits and new files are still committed.
                logger.warning("chat commit: git status failed for %s; listing %s separately", group_id, tree)
                taken["split"] = _listed_split(tree)
            else:
                taken["split"] = _split_status(status)
            return taken["split"]

        # At the edge level high a call that changed nothing through the server and still misses a step commits
        # nothing: what is left in the folder was changed around the refusal, or was there before.
        from flowgate.interaction.chat.edge import guard as edge_guard
        blocked = edge_guard.commit_refusal(run.get("token_id"))
        if blocked:
            left, kept_out = take_status(root)
            if not left and taken["status"] is not None:
                return _finish(run, group_id, _excluded_only(kept_out))
            result = {"committed": False, "commit": None, "commit_sha": None, "subject": None,
                      "message_source": None, "skipped_reason": blocked,
                      "file_count": len(left), "files": left[:PENDING_LIST_MAX]}
            _add_excluded(result, kept_out)
            return _finish(run, group_id, result)

        def prepare(wt_path: Path) -> tuple:
            # Under the commit's group lock: nothing changes the tree before staging uses it.
            pending, _excluded = take_status(wt_path)
            status = taken["status"]
            if status is None:
                # No trusted listing: never skip as no_changes here. Staging lists the tree
                # itself (untracked=None) and its empty index is what says no_changes.
                return None, subject_for(pending), None
            if not pending:
                return "no_changes", None, None
            return None, subject_for(pending), status[1]

        outcome = _gs().create_tr_commit(group_id, fallback_subject(group_id, 0), prepare=prepare)
        # Refused before prepare ran (busy, merge claim): read the tree now; nothing is staged from it.
        pending, excluded_now = taken["split"] if "split" in taken else take_status(root)
        if not pending and taken["status"] is not None:
            # a run whose only new files are ones the debris rule
            # keeps out used to end here without a word -- `.github/workflows/ci.yml` sat
            # uncommitted and nobody was told. Name them instead.
            return _finish(run, group_id, _excluded_only(excluded_now))
        subject = subject_for(pending)
        excluded = sorted(outcome.get("excluded_artifacts") or [])
        # A failed status reaches here even with nothing listed: the commit's own staging
        # decided (committed / no_changes / artifacts_only), or its refusal or failure is said.
        if not outcome.get("committed") and outcome.get("skipped_reason") in _NOTHING_TO_COMMIT:
            return _finish(run, group_id, _excluded_only(excluded))
        committed = list(outcome.get("committed_paths") or [])
        if outcome.get("committed") and outcome.get("commit_sha"):
            # the chat's commit gets its reflection, under the card its document belongs to ('' if
            # none); never raises.
            from flowgate.delivery.report.reflection import record as reflection
            reflection.record_commit(
                group_id=group_id, node_key=reflection.node_of_document(group_id, run.get("doc_ref")),
                commit_sha=str(outcome["commit_sha"]), commit_kind="work", root=root,
                doc_id=run.get("doc_ref"))
        result = {
            "committed": bool(outcome.get("committed")),
            "commit": outcome.get("commit"), "commit_sha": outcome.get("commit_sha"),
            "subject": outcome.get("subject") or commit_style.subject_of(subject), "message_source": source,
            "skipped_reason": outcome.get("skipped_reason"),
        }
        files = committed if result["committed"] else pending
        result["file_count"] = len(files)
        result["files"] = files[:PENDING_LIST_MAX]
        _add_excluded(result, excluded)
    except Exception:
        logger.warning("chat commit failed for run %s", run.get("run_id"), exc_info=True)
        result = {"committed": False, "commit": None, "commit_sha": None, "subject": None,
                  "message_source": None, "skipped_reason": "commit_failed",
                  "file_count": 0, "files": []}
    finished = _finish(run, group_id, result)
    if result["committed"]:
        _settle_card_merge(group_id)
    return finished


def _settle_card_merge(group_id: str) -> None:
    """Rule 4: after the commit was said, since the card's next steps may start here. Never raises: a conflict
    left open is still found by the periodic sweep."""
    try:
        from flowgate.delivery.gate.merge import conflict
        merge_id = conflict.settle_committed_graph_merge(group_id)
        if merge_id is not None:
            logger.info("chat commit ended the card merge %s in %s", merge_id, group_id)
    except Exception:
        logger.warning("chat commit: card merge not settled for %s", group_id, exc_info=True)


def _excluded_only(excluded: list[str]) -> Optional[dict]:
    """The result of a run that left only debris-rule files; None when it left nothing."""
    if not excluded:
        return None
    result = {"committed": False, "commit": None, "commit_sha": None, "subject": None,
              "message_source": None, "skipped_reason": EXCLUDED_ONLY,
              "file_count": 0, "files": []}
    _add_excluded(result, excluded)
    return result


def _add_excluded(result: dict, excluded: list[str]) -> None:
    from flowgate.ai.source import path_exclusion_rules
    result["excluded_count"] = len(excluded)
    result["excluded"] = [{"path": path, "reason": path_exclusion_rules.exclusion_reason(path)}
                          for path in excluded[:PENDING_LIST_MAX]]


def _finish(run: dict, group_id: str, result: Optional[dict]) -> Optional[dict]:
    """Record the outcome on the run and say it; nothing at all when there is none."""
    if result is None:
        return None
    run["chat_commit"] = result
    if result["committed"]:
        logger.info("chat run %s committed %s in %s", run.get("run_id"), result["commit"], group_id)
    _announce(run, result)
    return result


def _announce(run: dict, result: dict) -> None:
    """Rule 3: the outcome as a FlowGate turn of the chat. Never raises."""
    doc_id = run.get("doc_ref")
    if not doc_id:
        return
    try:
        from flowgate.workspace.conversation.repository import conversation_turns as turn_store
        from flowgate.workspace.conversation.turns import turn as conversation_turn_service
        body = turn_body(result, turn_store.latest_user_locale(doc_id))
        conversation_turn_service.append_turn(
            doc_id=doc_id,
            actor={"kind": "system", "display_name": SYSTEM_DISPLAY_NAME, "run_id": run.get("run_id")},
            body_raw=body,
            idempotency_key=f"chat-commit:{run.get('run_id')}",
            based_on_seq=turn_store.current_head_seq(doc_id),
        )
    except Exception:
        logger.warning("chat commit: announcing failed for run %s", run.get("run_id"), exc_info=True)


def turn_body(result: dict, locale: Optional[str]) -> str:
    """The FlowGate turn: what was committed, or why not and what is left."""
    s = _STRINGS.get(locale or "") or _STRINGS["ko"]
    files = list(result.get("files") or [])
    count = int(result.get("file_count") or len(files))
    lines: list[str] = []
    if result.get("committed"):
        lines.append(s["committed"].format(commit=result.get("commit") or "?",
                                           subject=result.get("subject") or "", n=count))
        if result.get("message_source") == "fallback":
            lines.append(s["fallback"])
    elif result.get("skipped_reason") == EXCLUDED_ONLY:
        lines.append(s["excluded_only"].format(n=int(result.get("excluded_count") or 0)))
    elif result.get("skipped_reason") == STEP_MISSING:
        lines.append(s["step_missing"].format(n=count))
    else:
        reason = result.get("skipped_reason") or "commit_failed"
        lines.append(s["failed"].format(reason=reason, n=count) if count else s["failed_plain"].format(reason=reason))
    if files:
        lines.append("")
        lines += [f"- `{_inline(path)}`" for path in files[:TURN_FILES_MAX]]
        if count > TURN_FILES_MAX:
            lines.append(f"- {s['more'].format(n=count - TURN_FILES_MAX)}")
    lines += _excluded_lines(result, s)
    if not result.get("committed") and result.get("skipped_reason") not in (EXCLUDED_ONLY, STEP_MISSING):
        lines += ["", s["retry"]]
    return "\n".join(lines)


def _excluded_lines(result: dict, s: dict) -> list[str]:
    """The files the debris rule kept out, each with its reason, then what to do."""
    excluded = list(result.get("excluded") or [])
    total = int(result.get("excluded_count") or len(excluded))
    if not total:
        return []
    lines = [""]
    if result.get("skipped_reason") != EXCLUDED_ONLY:
        lines += [s["excluded"].format(n=total), ""]
    for item in excluded[:TURN_FILES_MAX]:
        lines.append(f"- `{_inline(item.get('path') or '')}` ({item.get('reason') or '?'})")
    if total > TURN_FILES_MAX:
        lines.append(f"- {s['more'].format(n=total - TURN_FILES_MAX)}")
    return lines + ["", s["excluded_hint"]]


def _inline(path: str) -> str:
    """A path as one safe line inside a code span."""
    text = str(path).replace("\r", " ").replace("\n", " ").replace("`", "'")
    return " ".join(text.split())
