"""Write the task files into the evaluation Scratch and collect the target's work products.

``service`` re-exports every name defined here.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import hashlib
import json
import logging
import shutil
from pathlib import Path

from flowgate.ai.evaluation import answer_files
from flowgate.ai.evaluation.limits import (
    ARTIFACT_EXCERPT_CHARS, CHECKS_DIR, CONSTRAINTS_FILE, INSTRUCTION_FILE, MAX_ARTIFACT_FILES,
    MAX_ARTIFACT_READ_BYTES, OUTPUT_DIR, RESPONSE_FILE, SAMPLE_DIR, _SKIPPED_DIRS, _StageFailed,
)
from flowgate.ai.evaluation.repository import ai_evaluations as repo
from flowgate.ai.invoke.engine import runtime as probe

logger = logging.getLogger("flowgate.ai.evaluation.service")


# ── Scratch materialize / collect ─────────────────────────────────────────────────

def _write_inside(workspace: Path, relative: str, data: bytes) -> str:
    """Write one file under `workspace` (never outside it); returns its sha256."""
    root = workspace.resolve(strict=True)
    target = workspace / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if root not in target.parent.resolve(strict=True).parents and target.parent.resolve(strict=True) != root:
        raise _StageFailed("judge_output_invalid", "A task file escaped the workspace.")
    document_write_ports.write_gate("paths", [target], lambda: target.write_bytes(data))
    return hashlib.sha256(data).hexdigest()


def _materialize(workspace: Path, task: dict) -> dict[str, str]:
    """Lay out instruction.md / sample-project/ / expected-constraints.json / output/.
    The checks are not written here: the target must never see them."""
    (workspace / SAMPLE_DIR).mkdir()
    (workspace / OUTPUT_DIR).mkdir()
    baseline = {}

    def write(relative: str, data: bytes) -> None:
        baseline[relative] = _write_inside(workspace, relative, data)

    write(INSTRUCTION_FILE, f"# {task['title']}\n\n{task['instruction']}\n".encode("utf-8"))
    write(CONSTRAINTS_FILE, json.dumps({"title": task["title"], "summary": task["summary"],
                                        "constraints": task["constraints"], "criteria": task["criteria"]},
                                       ensure_ascii=False, indent=2).encode("utf-8"))
    for item in task["files"]:
        write(f"{SAMPLE_DIR}/{item['path']}", item["content"].encode("utf-8"))
    return baseline


def _write_answer_files(workspace: Path, root: str, report: str, replies: str | None = None) -> None:
    """Lay out the work product of a target that answered in text: the whole reply (or `replies`,
    every round's reply) as output/RESPONSE.md, and each file the reply gives (a path, then a fenced
    code block) at that path under output/ or sample-project/ -- where a CLI on this server would
    have written it."""
    base = workspace.resolve(strict=True)
    response = workspace / OUTPUT_DIR / RESPONSE_FILE
    text = report if replies is None else replies
    document_write_ports.write_gate("paths", [response], lambda: response.write_text(text, encoding="utf-8"))
    for relative, content in answer_files.files_in_answer(report, root, (OUTPUT_DIR, SAMPLE_DIR)).items():
        target = workspace / relative
        if relative.lower() == f"{OUTPUT_DIR}/{RESPONSE_FILE}".lower():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            parent = target.parent.resolve(strict=True)
            if parent != base and base not in parent.parents:
                continue
            if target.is_symlink() or (target.exists() and probe._is_reparse_or_symlink(target)):
                continue
            document_write_ports.write_gate(
                "paths", [target], lambda target=target, content=content: target.write_text(content, encoding="utf-8"))
        except OSError:
            # A name that cannot be written (a file where a folder is named, ...) is left out;
            # the reply itself is already in RESPONSE.md.
            logger.warning("AI evaluation answer file could not be written: %s", relative)


def _write_checks(workspace: Path, files: list[dict]) -> None:
    """checks/ holds only the judge's check files: whatever the target left there goes first."""
    folder = workspace / CHECKS_DIR
    if probe._is_reparse_or_symlink(folder) or folder.is_file():
        if folder.exists() or folder.is_symlink():
            folder.unlink()
    elif folder.is_dir():
        shutil.rmtree(folder)
    for item in files:
        _write_inside(workspace, f"{CHECKS_DIR}/{item['path']}", item["content"].encode("utf-8"))


def _read_text(path: Path) -> str | None:
    try:
        if probe._is_reparse_or_symlink(path) or path.stat().st_size > MAX_ARTIFACT_READ_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace")


def _collect(workspace: Path, baseline: dict[str, str]) -> list[dict]:
    items = []
    for path in sorted(workspace.rglob("*")):
        if len(items) >= MAX_ARTIFACT_FILES:
            break
        relative = path.relative_to(workspace).as_posix()
        if any(part in _SKIPPED_DIRS for part in relative.split("/")[:-1]) or relative.startswith(CHECKS_DIR + "/"):
            continue
        if probe._is_reparse_or_symlink(path) or not path.is_file():
            continue
        try:
            data = path.read_bytes() if path.stat().st_size <= MAX_ARTIFACT_READ_BYTES else None
            size = path.stat().st_size
        except OSError:
            continue
        digest = hashlib.sha256(data).hexdigest() if data is not None else None
        origin = ("created" if relative not in baseline else
                  "unchanged" if digest == baseline[relative] else "modified")
        text = _read_text(path)
        items.append({"path": relative, "size": size, "sha256": digest, "origin": origin,
                      "excerpt": repo.redact(text[:ARTIFACT_EXCERPT_CHARS], ARTIFACT_EXCERPT_CHARS)
                      if text is not None else None})
    return items
