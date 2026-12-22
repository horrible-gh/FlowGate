"""Token issuance: the conflict-resolution mention and the merge-review write-plan section.

Split out of ``routes``; ``routes`` re-exports every name defined here.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.prompt.mention import service as mention_service
from flowgate.delivery.gate.merge import review as git_service
from flowgate.workspace.project.templates import provision as template_provision


# the marker patterns resolve_conflicts' own parser uses
# (git_service._CONFLICT_OPEN_RE/_CLOSE_RE, git/conflict.py _CONFLICT_BASE_RE/_SEP_RE), so
# chunk N in the mention is chunk N when a `chunks` submission is assembled.
_CHUNK_BASE_RE = re.compile(r"^\|{7}( |$)")
_CHUNK_SEP_RE = re.compile(r"^={7}$")


def _split_conflict_chunks(content: str) -> list[dict]:
    chunks: list[dict] = []
    state: Optional[str] = None
    current = {"ours": [], "base": [], "theirs": []}
    ours_label = ""
    theirs_label = ""
    start_line = 0
    # Line numbers count the way `/remote/read` start_line/end_line do (str.splitlines),
    # so a chunk's range can be read back as-is.
    for line_no, line in enumerate(content.splitlines(), start=1):
        if git_service._CONFLICT_OPEN_RE.match(line):
            state = "ours"
            current = {"ours": [], "base": [], "theirs": []}
            ours_label = line[7:].strip()
            theirs_label = ""
            start_line = line_no
            continue
        if state == "ours" and _CHUNK_BASE_RE.match(line):
            state = "base"
            continue
        if state in ("ours", "base") and _CHUNK_SEP_RE.match(line):
            state = "theirs"
            continue
        if state == "theirs" and git_service._CONFLICT_CLOSE_RE.match(line):
            theirs_label = line[7:].strip()
            chunks.append({
                "ours_label": ours_label,
                "theirs_label": theirs_label,
                "start_line": start_line,
                "end_line": line_no,
                "ours": current["ours"],
                "base": current["base"],
                "theirs": current["theirs"],
            })
            state = None
            continue
        if state in current:
            current[state].append(line)
    return chunks


def _conflict_task_section(kind: str, tr: dict) -> str:
    """The mention's task paragraph — the one part a TR conflict cannot share.

    Everything else about a conflict is genuinely the same for both kinds: the same chunk
    payload, the same bound endpoint, the same "no markers left" completion test. The task
    is not. A merge asks "combine these two branches"; a revert asks "remove exactly what
    this TR did and keep everything that landed on top", and an AI told to merge that will
    happily keep both sides — which reads as a clean resolution and silently re-applies the
    commit the person just asked to cancel.
    """
    if kind == "group_update":
        # An update conflict used to get the merge paragraph below. That
        # told the worker a person approves the result (nobody does: the accepted submission IS
        # the commit) and never said which side is which - here the sides are the reverse of a
        # finalize merge.
        return (
            "## Git conflict auto-resolve task (base update)\n"
            "---\n"
            "The base branch is being merged INTO this Flow's own work branch, and both changed "
            "the same lines. In every chunk `ours` (the `<<<<<<< HEAD` block) is THIS FLOW's "
            "branch and `theirs` (the `>>>>>>>` block) is the BASE branch - work other Flows "
            "already merged. `base` is the common ancestor: read it to see what each side "
            "actually changed.\n"
            "Resolve every conflict so that BOTH sides' intent survives: this Flow's work stays, "
            "and nothing the base branch gained is lost. Keeping both blocks verbatim is a "
            "resolution only when the two are genuinely independent; when they are two versions "
            "of the same thing, merge them into the one version that does what both authors "
            "wanted.\n"
            "Git already merged the base branch's other changes into the rest of each conflicted "
            "file. Start from the conflicted file as it is now and replace only the marker "
            "blocks - do NOT submit this Flow's old copy of the file, which would undo those "
            "changes (the server refuses it).\n"
            "Before you decide a chunk, read the whole file and the surrounding code with the "
            "read/grep/glob/diff/log/show tools - a chunk resolved correctly in isolation can "
            "still leave a name undefined, an import dropped or a branch unreachable.\n"
            "Do not ask the user to choose chunks. Produce each resolved file -- its complete "
            "contents, or every one of its chunks resolved -- with all conflict markers "
            "removed, then call the bound resolve endpoint.\n"
            "There is NO human review step here: once the last conflict is accepted the server "
            "commits the merge at once and answers `updated`, and the Git run that was waiting "
            "continues by itself. A 422 answer means nothing was written: read its `details`, "
            "fix exactly what it names and submit again - do not end your run while "
            "`remaining_conflicts` is not empty. If `details.files[].supersede_ready` is present, "
            "resend the same content with that `supersede` declaration added.\n\n"
        )
    if kind not in ("tr_revert", "tr_reapply"):
        # #5 (the resolution came back wrong). This branch used to say two
        # sentences — resolve autonomously, strip the markers — which is a description of a
        # SYNTACTICALLY finished file, not of a correct merge. It also still described the
        # pre-the earlier implementation world where a submission committed: since the earlier implementation a general merge stops at
        # `resolved_pending_review` and a person reads the whole candidate diff, exactly as
        # the tr_* branch below has always told its worker. Both facts belong in the task.
        return (
            "## Git conflict auto-resolve task\n"
            "---\n"
            "Two branches changed the same lines. Resolve every conflict so that BOTH sides' "
            "intent survives — carry over each side's behaviour change, not each side's text. "
            "Keeping both blocks verbatim is a resolution only when the two are genuinely "
            "independent; when they are two versions of the same thing, merge them into the "
            "one version that does what both authors wanted. The `base` block in a zdiff3 "
            "chunk is the common ancestor: read it to see what each side actually changed.\n"
            "Before you decide a chunk, read the whole file and the surrounding code with the "
            "read/grep/glob/diff/log/show tools — a chunk resolved correctly in isolation can "
            "still leave a name undefined, an import dropped or a branch unreachable.\n"
            "Do not ask the user to choose chunks. Produce each resolved file -- its complete "
            "contents, or every one of its chunks resolved -- with all conflict markers "
            "removed, then call the bound resolve endpoint.\n"
            "Your call ends at `resolved_pending_review`, not at a commit: a person reads the "
            "whole candidate diff and presses the approve button. Leave the tree in the state "
            "you would want them to read, and say in your final message which chunks you were unsure "
            "about — an honest doubt is cheaper for them than a confident wrong merge.\n\n"
        )
    code = tr.get("doc_code") or "a TR"
    subject = tr.get("subject") or ""
    if kind == "tr_revert":
        goal = (
            f"The group worktree is UNDOING the commit that {code} made when it was approved "
            f"(\"{subject}\"), and later work touches the same lines.\n"
            "Resolve every file so that ONLY that commit's changes are removed and every later "
            "change survives byte for byte."
        )
    else:
        goal = (
            f"The group worktree is PUTTING BACK the commit that {code} made "
            f"(\"{subject}\") after a rewind cancelled it, and other work has landed since.\n"
            "Resolve every file so that only that commit's changes return and nothing written "
            "after the cancel is lost."
        )
    return (
        "## TR commit conflict — auto-resolve task\n"
        "---\n"
        "This is NOT a branch merge. Do not resolve it by keeping both sides.\n"
        f"{goal}\n"
        "Do not ask the user to choose chunks. Produce complete file contents with all conflict "
        "markers removed, then call the bound resolve endpoint.\n"
        "Your call ends at `resolved_pending_review`, not at a commit: a person reads the diff and "
        "presses the commit button. Leave the tree in the state you would want them to read.\n\n"
    )


# the ko/en/ja procedure copy for the merge-review
# write-plan channel's ONLY instructional text -- the JSON schema, URL, and header lines
# below stay identical across locales (an API contract, not product copy).
_WRITE_PLAN_COPY = {
    "ko": {
        "heading": "## Write plan 제출",
        "intro": (
            "이 재지시는 [수정 적용]으로 시작되었습니다 — 질문/설명이 아니라 실제 소스 변경을 요구합니다. "
            "직접 파일을 쓰는 도구는 이 실행에 없습니다: 아래 anchored write plan을 만들어 이 창구로 "
            "제출하는 것이 유일한 반영 경로이며, 서버가 격리된 곳에서 검증한 뒤 원자적으로 반영하거나 "
            "실패 시 그대로 롤백합니다."
        ),
        "note_test_edits_allowed": (
            "테스트 경로 편집이 이번 재지시에서 허용되었습니다 (allow_test_edits=true) — "
            "제품 코드와 같은 절차로 operations[]에 넣어도 됩니다."
        ),
        "note_test_edits_denied": (
            "테스트 경로(server/tests/**, client/tests/**, 경로 세그먼트 test/tests)의 변경은 "
            "operations[]에 넣지 마십시오 — 이유와 함께 held_test_operations[]에만 넣고, "
            "적용되지 않은 채 사람에게 표시됩니다."
        ),
        "bullet_fingerprint": (
            "- `base_fingerprint`은 위 세션이 보여준 `review_fingerprint`와 정확히 같아야 합니다 (달라졌으면 "
            "제출 전에 read/grep/glob/stat/diff/log/show 도구로 현재 상태를 다시 확인하십시오)."
        ),
        "bullet_anchor": (
            "- `edit`의 `anchor.body_base64`는 치환 대상 자체의 정확한 바이트이며, 적용 전 파일에서 겹치지 "
            "않는 일치 수가 `expected_count`와 정확히 같아야 합니다."
        ),
        "bullet_create_file": (
            "- `create_file`은 세션이 보여준 스냅샷에 없는 경로에만 허용됩니다 — 기존 파일을 덮어쓰는 "
            "fallback이 아닙니다."
        ),
        "bullet_bytes_paths": (
            "- 모든 바이트 필드는 base64입니다. 경로는 프로젝트 소스 루트 상대 경로이며 절대 경로, `..`, "
            "`.git` 내부 경로는 거절됩니다."
        ),
        "bullet_token_binding": (
            "- 이 창구는 이 group_id와 merge_id에 바인딩된 토큰만 받습니다. 다른 git/config/finalize "
            "엔드포인트는 이 토큰으로 접근할 수 없습니다."
        ),
    },
    "en": {
        "heading": "## Write plan submission",
        "intro": (
            "This re-instruction was started with [Apply changes] -- it requires an actual source "
            "change, not a question or an explanation. There is no tool that writes files directly "
            "in this run: building the anchored write plan below and submitting it to this endpoint "
            "is the only path to affect the tree, and the server validates it in isolation before "
            "applying it atomically, or rolling back untouched on failure."
        ),
        "note_test_edits_allowed": (
            "Test-path edits were allowed for this re-instruction (allow_test_edits=true) -- they "
            "may go into operations[] through the same procedure as product code."
        ),
        "note_test_edits_denied": (
            "Do not put changes to test paths (server/tests/**, client/tests/**, any path segment "
            "named test/tests) into operations[] -- put them only into held_test_operations[] with "
            "a reason; they are shown to a human, unapplied."
        ),
        "bullet_fingerprint": (
            "- `base_fingerprint` must exactly match the `review_fingerprint` shown by the session "
            "above (if it has changed, re-check the current state with the read/grep/glob/stat/diff/"
            "log/show tools before submitting)."
        ),
        "bullet_anchor": (
            "- `edit`'s `anchor.body_base64` must be the exact bytes of the replacement target "
            "itself, and the number of non-overlapping matches in the file before applying must "
            "equal `expected_count` exactly."
        ),
        "bullet_create_file": (
            "- `create_file` is only allowed for a path absent from the snapshot the session showed "
            "-- it is not a fallback for overwriting an existing file."
        ),
        "bullet_bytes_paths": (
            "- All byte fields are base64. Paths are relative to the project source root; absolute "
            "paths, `..`, and paths inside `.git` are rejected."
        ),
        "bullet_token_binding": (
            "- This endpoint only accepts a token bound to this group_id and merge_id. Other git/"
            "config/finalize endpoints cannot be reached with this token."
        ),
    },
    "ja": {
        "heading": "## Write plan の提出",
        "intro": (
            "この再指示は[修正を適用]で始まりました — 質問や説明ではなく、実際のソース変更を要求します。"
            "このランには直接ファイルを書き込むツールはありません: 以下のanchored write planを作成して"
            "この窓口に提出することが唯一の反映経路であり、サーバーが分離された場所で検証したうえで"
            "原子的に反映するか、失敗時はそのままロールバックします。"
        ),
        "note_test_edits_allowed": (
            "この再指示ではテストパスの編集が許可されています(allow_test_edits=true) — "
            "製品コードと同じ手順でoperations[]に入れても構いません。"
        ),
        "note_test_edits_denied": (
            "テストパス(server/tests/**、client/tests/**、パスのセグメントがtest/testsのもの)の変更は "
            "operations[]に入れないでください — 理由とともにheld_test_operations[]にのみ入れ、"
            "適用されないまま人に表示されます。"
        ),
        "bullet_fingerprint": (
            "- `base_fingerprint`は上のセッションが示した`review_fingerprint`と正確に一致している必要が "
            "あります(変わっていた場合は提出前にread/grep/glob/stat/diff/log/showツールで現在の状態を "
            "再確認してください)。"
        ),
        "bullet_anchor": (
            "- `edit`の`anchor.body_base64`は置換対象そのものの正確なバイトであり、適用前のファイルで "
            "重複しない一致数が`expected_count`と正確に一致する必要があります。"
        ),
        "bullet_create_file": (
            "- `create_file`はセッションが示したスナップショットに存在しないパスにのみ許可されます "
            "— 既存ファイルを上書きするフォールバックではありません。"
        ),
        "bullet_bytes_paths": (
            "- すべてのバイトフィールドはbase64です。パスはプロジェクトソースルートからの相対パスであり、"
            "絶対パス、`..`、`.git`内部のパスは拒否されます。"
        ),
        "bullet_token_binding": (
            "- この窓口はこのgroup_idとmerge_idに紐づけられたトークンのみを受け付けます。他のgit/config/"
            "finalizeエンドポイントはこのトークンでアクセスできません。"
        ),
    },
}


def _build_write_plan_section(
    *, group_id: Optional[str], merge_id: int, raw_token: str, api_base_url: str, allow_test_edits: bool,
    locale: str = "ko",
) -> str:
    """The ONLY way this run's write turn can change the source tree. There is no write
    tool in this run's read-only toolset (SCOPE_BOUND_TOOLS demotes
    action_scope=resolve_conflict to "read") — the anchored plan below, submitted
    to the bound endpoint, is the sole channel, and the server validates and
    applies it in isolation (git_service's apply engine), never trusting the
    plan's own claims about the source tree."""
    from flowgate.delivery.gate.repository import git_integration as db_git

    copy = _WRITE_PLAN_COPY[template_provision.normalize_locale(locale)]
    session = db_git.get_session(merge_id)
    context = db_git.session_context(session) if session is not None else {}
    base_fingerprint = context.get("review_fingerprint") or "<unknown — the review screen was not in a pending state>"
    write_plan_url = f"{api_base_url}{git_service.merge_route_prefix(merge_id, group_id)}/write-plan-token"
    test_edit_note = (
        copy["note_test_edits_allowed"] if allow_test_edits else copy["note_test_edits_denied"]
    )
    example = {
        "schema_version": "flowgate.write-plan.v1",
        "base_fingerprint": base_fingerprint,
        "operations": [
            {
                "operation_id": "op1",
                "kind": "edit",
                "path": "server/modules/example.py",
                "expected_before_blob": "<git blob oid of the file BEFORE this edit>",
                "anchor": {"body_base64": "<exact non-empty preimage bytes, base64>", "expected_count": 1},
                "replacement_bytes_base64": "<replacement bytes, base64>",
                "purpose": "<non-empty reason>",
            },
            {
                "operation_id": "op2",
                "kind": "create_file",
                "path": "server/modules/new_file.py",
                "absent": True,
                "content_bytes_base64": "<complete bytes, base64>",
                "mode": "100644",
                "purpose": "<non-empty reason>",
            },
        ],
        "held_test_operations": [],
    }
    return (
        f"{copy['heading']}\n"
        "---\n"
        f"{copy['intro']}\n\n"
        f"POST {write_plan_url}\n"
        f"Authorization: Bearer {raw_token}\n"
        "Content-Type: application/json\n\n"
        "```json\n"
        f"{json.dumps(example, ensure_ascii=False, indent=2)}\n"
        "```\n\n"
        f"{copy['bullet_fingerprint']}\n"
        f"{copy['bullet_anchor']}\n"
        f"{copy['bullet_create_file']}\n"
        f"{copy['bullet_bytes_paths']}\n"
        f"- {test_edit_note}\n"
        f"{copy['bullet_token_binding']}\n\n"
    )


_SUPERSEDE_MENTION_SECTION = (
    # the one case where the correct result equals one side verbatim.
    # Worded as a narrow exception with server-side evidence, never as a shortcut.
    "For a target-side move, use companion_candidates from the conflict payload. On the original "
    "file send companion_files: [{path, content}] with the moved file in full, preserving the "
    "incoming chunk there, and supersede side=ours with a reason. Unrelated paths are rejected.\n\n"
    "## Superset declaration (`supersede`)\n"
    "---\n"
    "A chunk resolved to exactly one side's text, where BOTH sides changed it, is rejected "
    "with 422 `conflict_side_dropped` (the response lists every such file, chunk and line range). "
    "Normally the fix is to merge both sides' changes into that chunk.\n"
    "Only when the side you kept ALREADY contains the other side's changes (each line the "
    "other side added over `base` is still there verbatim, or was changed in the same place) "
    "may you declare it on that file. The same holds when the kept side restructured the code "
    "(a function split or rewritten) so the other side's lines no longer fit in place: every "
    "line the other side added must then still be somewhere in the file you submit - moved "
    "into the new structure, or reworded there - and a line that has no counterpart anywhere "
    "in the file must be added back before you declare:\n\n"
    "{\"path\": \"...\", \"content\": \"...\", "
    "\"supersede\": {\"side\": \"ours|theirs\", \"reason\": \"<why the kept side contains the other side>\"}}\n\n"
    "The server checks the evidence and rejects a false declaration with 422 "
    "`conflict_supersede_invalid` (declared side not the one kept, a line of the other side "
    "removed outright, fewer lines kept than changed, or no rejected chunk in that file). "
    "A declared merge is never auto-approved: a person reads the replaced lines before approving. "
    "Do not invent lines to make a one-side resolution look merged.\n\n"
)


_SUPERSEDE_REVIEW_SENTENCE = (
    "A declared merge is never auto-approved: a person reads the replaced lines before approving. "
)
assert _SUPERSEDE_REVIEW_SENTENCE in _SUPERSEDE_MENTION_SECTION


def _build_conflict_mention(
    *,
    group_id: Optional[str],
    project_id: str,
    merge_id: int,
    scratch_dir: str,
    raw_token: str,
    api_base_url: str,
    write_requested_by_human: bool = False,
    allow_test_edits: bool = False,
    locale: str = "ko",
) -> Optional[str]:
    # an ordinary branch merge is listed and resolved through its project-scoped
    # routes; everything else in this mention (chunks, inline limit, reading contract,
    # supersede, write plan) is the same contract.
    _owner_group, owner_project = git_service.merge_session_owner_args(merge_id, group_id)
    conflicts = (
        git_service.list_conflicts(None, merge_id, project_id=owner_project)
        if owner_project else git_service.list_conflicts(group_id, merge_id)
    )
    files = conflicts.get("files") or []
    resolve_url = f"{api_base_url}{git_service.merge_route_prefix(merge_id, group_id)}/resolve-token"
    eol_only = set(conflicts.get("eol_only_paths") or [])
    open_files: list[tuple[dict, list[dict]]] = []
    resolved_files: list[dict] = []
    for file in files:
        # 2026-09-23 incident: each file used to also carry `raw_content: content` — the
        # whole file a second time — which alone produced a ~3.94M-char prompt.
        chunks = _split_conflict_chunks(file.get("content") or "")
        if chunks:
            open_files.append((file, chunks))
        else:
            resolved_files.append({
                "path": file.get("path"),
                "reason": "eol_only" if file.get("path") in eol_only else "resolved",
            })
    # chunk TEXT rides along only while the whole set is small. Past that the
    # mention carries where each chunk is and the worker reads it through the remote
    # source tools — a large conflict set (24 chunks, ~53k chars of chunk JSON) would
    # otherwise make the first prompt scale with the conflict, not with the task.
    inline = sum(
        len(json.dumps(chunks, ensure_ascii=False, indent=2)) for _file, chunks in open_files
    ) <= CONFLICT_INLINE_CHUNKS_MAX_CHARS
    chunks_payload = [
        {
            "path": file.get("path"),
            "conflict_count": file.get("conflict_count"),
            "chunks": chunks if inline else [_conflict_chunk_location(i, c) for i, c in enumerate(chunks, 1)],
        }
        for file, chunks in open_files
    ]
    kind = conflicts.get("kind") or "merge"
    tr = conflicts.get("tr_conflict") or {}
    payload = {
        "group_id": group_id,
        "merge_id": merge_id,
        "kind": kind,
        **({"project_id": owner_project, "owner_type": "branch_merge",
            "source_branch": conflicts.get("source_branch"),
            "target_branch": conflicts.get("target_branch")} if owner_project else {}),
        "branch": conflicts.get("branch"),
        "base_branch": conflicts.get("base_branch"),
        "tr_conflict": conflicts.get("tr_conflict") or None,
        "refs": conflicts.get("refs") or None,
        **({"sides": {"ours": "this Flow's branch", "theirs": "the base branch"}}
           if kind == "group_update" else {}),
        "chunk_text": "inline" if inline else "omitted",
        "files": chunks_payload,
    }
    if conflicts.get("companion_candidates"):
        payload["companion_candidates"] = conflicts["companion_candidates"]
    if resolved_files:
        payload["resolved_files"] = resolved_files
    write_plan_section = (
        _build_write_plan_section(
            group_id=group_id, merge_id=merge_id, raw_token=raw_token,
            api_base_url=api_base_url, allow_test_edits=allow_test_edits,
            locale=locale,
        )
        if write_requested_by_human else ""
    )
    binding = (
        "The bearer token is bound to exactly this project's branch merge (merge_id) — it has no "
        "group. Other git/config/finalize endpoints are not authorized.\n\n"
        if owner_project else
        "The bearer token is bound to exactly this group_id and merge_id. Other git/config/finalize endpoints are not authorized.\n\n"
    )
    return (
        terminal_prompt.prepare("## Document information\n"
        "---\n"
        f"project: {project_id}\n"
        + (
            f"group: {group_id}\n" if not owner_project else
            "owner: branch_merge (project-scoped, no group)\n"
            f"source_branch: {conflicts.get('source_branch')}\n"
            f"target_branch: {conflicts.get('target_branch')}\n"
        )
        + "type: git_conflict\n"
        f"merge_id: {merge_id}\n\n"
        + _conflict_task_section(kind, tr)
        + "## Bound resolve endpoint\n"
        "---\n"
        f"POST {resolve_url}\n"
        f"Authorization: Bearer {raw_token}\n"
        "Content-Type: application/json\n\n"
        "{\n"
        "  \"files\": [\n"
        "    {\"path\": \"<project-source-root relative path>\", \"content\": \"<complete resolved file content>\"}\n"
        "  ],\n"
        "  \"complete\": true\n"
        "}\n\n"
        "Instead of `content`, a file may carry `chunks`: one object for every chunk of that "
        "file, with `chunk` (its number in the conflict session below) and `content` (the lines "
        "that replace its whole marker block). The server rebuilds the file from them and checks "
        "it exactly like `content`.\n\n"
        + binding
        + (
            # an update conflict has no reviewer: the accepted submission is the commit.
            _SUPERSEDE_MENTION_SECTION.replace(_SUPERSEDE_REVIEW_SENTENCE, "")
            if kind == "group_update" else _SUPERSEDE_MENTION_SECTION
        )
        + write_plan_section
        + _conflict_reading_section(
            api_base_url, inline=inline, has_open=bool(open_files),
            refs=payload["refs"], kind=kind,
        )
        + _conflict_remote_source_section(api_base_url, raw_token)
        + "## Conflict session\n"
        "---\n"
        "```json\n"
        f"{_conflict_session_json(payload)}\n"
        "```\n", kind='conflict', locale=locale)
    )


# the most chunk JSON the mention still inlines as text. A single small
# conflict (the everyday case) keeps its chunks in the prompt; a set of 24 chunks
# (~53k chars) do not.
CONFLICT_INLINE_CHUNKS_MAX_CHARS = 4_000


def _conflict_chunk_location(index: int, chunk: dict) -> dict:
    """Where a chunk is, without its text: marker lines plus each side's line count."""
    return {
        "chunk": index,
        "start_line": chunk["start_line"],
        "end_line": chunk["end_line"],
        "ours_lines": len(chunk["ours"]),
        "base_lines": len(chunk["base"]),
        "theirs_lines": len(chunk["theirs"]),
    }


def _conflict_session_json(value, level: int = 0) -> str:
    """``json.dumps(indent=2)`` except that an object holding only scalars stays on one
    line — a chunk location is one line, not eight."""
    pad = "  " * (level + 1)
    if isinstance(value, dict) and value:
        if not any(isinstance(v, (dict, list)) for v in value.values()):
            # Location rows repeat many times. Keep one readable row per chunk,
            # but omit redundant JSON spaces so transport guidance fits as well.
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        items = ",\n".join(
            f"{pad}{json.dumps(k, ensure_ascii=False)}: {_conflict_session_json(v, level + 1)}"
            for k, v in value.items()
        )
        return "{\n" + items + "\n" + "  " * level + "}"
    if isinstance(value, list) and value:
        items = ",\n".join(f"{pad}{_conflict_session_json(v, level + 1)}" for v in value)
        return "[\n" + items + "\n" + "  " * level + "]"
    return json.dumps(value, ensure_ascii=False)


def _conflict_remote_source_section(api_base_url: str, raw_token: str) -> str:
    """The "Remote project source CRUD" section every other worker mention carries
    so the read tools requested in the task paragraph have an address. English,
    like the rest of this mention; the tool list is tool_registry's judgment for
    resolve_conflict — the read tools only."""
    section = mention_service._remote_source_crud_section(
        api_base_url, raw_token, None, "en", action_scope="resolve_conflict",
    )
    return section + "\n\n" if section else ""


def _conflict_reading_section(
    api_base_url: str, *, inline: bool, has_open: bool, refs: Optional[dict],
    kind: str = "merge",
) -> str:
    """How to read the conflicts and hand the result back."""
    if not has_open:
        return (
            "## Reading the conflicts\n"
            "---\n"
            "No file in this session has conflict markers left (see `resolved_files`). "
            "Finish with {\"files\": [], \"complete\": true} to the bound resolve endpoint.\n\n"
        )
    read_url = f"{api_base_url}/remote/read"
    lines = [
        "## Reading the conflicts",
        "---",
        "`files` lists every file that still has conflicts. For each chunk, `start_line`/"
        "`end_line` are the 1-based lines of its `<<<<<<<` and `>>>>>>>` markers in the "
        "conflicted file as it is now.",
        (
            "The chunk text is included below."
            if inline else
            "The chunk text is NOT included — read it with the remote source tools."
        ),
        f"- A chunk and its surroundings: POST {read_url} "
        "{\"path\": \"<path>\", \"start_line\": <max(1, start_line - 40)>, "
        "\"end_line\": <end_line + 40>} "
        "with the bearer token below. This reads the conflicted file itself, which is not "
        "your working directory's copy.",
    ]
    if refs:
        # an update conflict merges the base INTO the group branch: the sides are reversed.
        ours_name, theirs_name = (
            ("this Flow's branch", "the base branch") if kind == "group_update"
            else ("the base branch", "the group branch")
        )
        lines.append(
            f"- Whole versions of each side: add \"ref\": \"{refs.get('ours')}\" (ours, "
            f"{ours_name}) or \"ref\": \"{refs.get('theirs')}\" (theirs, {theirs_name})."
        )
    lines += [
        "- Remote write, patch and remove are not available to this run. The bound resolve "
        "endpoint is the only way to change a file, and it validates every chunk.",
        "- Build each resolved file with a script in your scratch directory "
        "(FLOWGATE_SCRATCH): fetch the conflicted file, replace each chunk, and let the script "
        "JSON-encode the request body. Do not type a large file into JSON by hand; sending "
        "`chunks` instead of `content` keeps the body to the resolved chunks. You may "
        "send files one at a time with \"complete\": false and set \"complete\": true on the last. "
        "Each accepted call answers with `remaining_conflicts`.",
        "- `resolved_files` need nothing from you. `eol_only` means both sides differed only "
        "in CRLF/LF and the file was already merged on normalised line endings.",
    ]
    return "\n".join(lines) + "\n\n"
