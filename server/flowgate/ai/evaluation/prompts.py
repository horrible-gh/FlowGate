"""Judge and target prompts of an AI evaluation.

``service`` re-exports every name defined here.
"""
from __future__ import annotations

import re
from pathlib import Path

from flowgate.ai.evaluation.artifacts import _read_text
from flowgate.ai.evaluation.limits import (
    CHECKS_DIR, CHECKS_UNTRUSTED, CONSTRAINTS_FILE, CRITERIA, CRITERION_KEYS, INSTRUCTION_FILE, MAX_ARTIFACT_FILES,
    OUTPUT_DIR, RESPONSE_FILE, REVIEW_ARTIFACT_BUDGET_CHARS, SAMPLE_DIR, STDLIB_NOTE, TARGET_COMMAND_TIMEOUT_SEC,
    TARGET_FILE_BUDGET_CHARS, TARGET_FILE_NAMES_MAX, TARGET_MAX_ROUNDS, TARGET_RUNS_PER_ROUND, TARGET_TIMEOUT_SEC,
    _SKIPPED_DIRS,
)
from flowgate.ai.invoke.engine import runtime as probe


# ── Judge / target contracts ─────────────────────────────────────────────────────

def _eval_dir_name(evaluation_id: str) -> str:
    return "eval_" + evaluation_id.removeprefix("aie_")[:12]


def _criteria_lines() -> str:
    return "\n".join(f'- "{key}": {text}' for key, text in CRITERIA)


def _prepare_prompt(language: str, root: str, fixed: dict | None = None) -> str:
    keys = ", ".join(f'"{key}"' for key in CRITERION_KEYS)
    if fixed:
        given = "\n".join(f"- {item}" for item in fixed["constraints"]) or "- (none)"
        design = f"""The task is FIXED by an evaluation set. Do not change it.
Instruction (copy it unchanged into "instruction"):
{fixed['instruction']}
Constraints (fixed; the server writes them itself, so reply with "constraints": []):
{given}
Provide the starting files the instruction needs, a title, a summary, the checks and the standard below."""
        note = f'The server adds "{STDLIB_NOTE}" to the instruction the TARGET receives.'
        rules = f"""Rules for the checks of a FIXED task: the instruction cannot be changed, so the checks may use only
the file names, module, function and class names, and behaviour that the fixed instruction above states.
If the instruction names no files, functions or classes, the checks must test only observable behaviour
(the content of the output files, the result of running the deliverable) and must not import or expect any
specific name. The checks run from `{root}/`, so they must put the deliverables on the import path
themselves (for example add `{OUTPUT_DIR}` to `sys.path`) before importing them."""
    else:
        design = """Design ONE realistic, self-contained software task that another AI (the TARGET) will perform
inside the evaluation directory. The task must be finishable in about 20 minutes
without network access or external services, must require real work (writing or changing files,
reasoning, checking the result), and must have an objectively checkable outcome."""
        note = f'State "{STDLIB_NOTE}" in the instruction.'
        rules = f"""Rules for a new task, so that anyone who follows the instruction alone can pass the checks:
- The instruction MUST state the exact path of every deliverable (for example `{OUTPUT_DIR}/name.py`), the
  name of every module, function or class that the checks import or call together with its arguments and
  return shape, and, if the checks run a program on the command line, how to run it and its input and
  output format.
- The checks may use only the file names, names and behaviour written in the instruction. They must not
  expect any name, format or behaviour that the instruction does not state.
- The checks run from `{root}/`, so they must put the deliverables on the import path themselves (for
  example add `{OUTPUT_DIR}` to `sys.path`) before importing them.
- The TARGET can run its own tests with `python -m unittest ...` while it works. Tell the TARGET in the
  instruction to verify its result that way."""
    return f"""You are the JUDGE of an AI capability evaluation. The evaluation directory is `{root}/`.
{design}
The deliverables must be buildable with the Python standard library only. {note}
The server lays out the directory from your reply:
  {root}/{INSTRUCTION_FILE}             your "instruction"
  {root}/{SAMPLE_DIR}/                  your starting "files" (may be empty)
  {root}/{CONSTRAINTS_FILE}   your "constraints" and "criteria"
  {root}/{OUTPUT_DIR}/                  where the TARGET must put its deliverables
Do not create or modify any files yourself.

Also write the checks that test the TARGET's result. The TARGET never sees them: after the TARGET
finishes, the server writes your check "files" under `{root}/{CHECKS_DIR}/` (paths relative to it) and
runs "command" from `{root}/`. The checks read the deliverables in `{OUTPUT_DIR}/` and
`{SAMPLE_DIR}/`. Use only the standard library `unittest`; the command must be
`python -m unittest ...`, for example "python -m unittest discover -s {CHECKS_DIR}".

{rules}

Also write, for this specific task, what good performance looks like for each criterion:
{_criteria_lines()}

Write every human-readable text value in {language}.
Reply with ONLY one JSON object, no prose before or after it:
{{
  "title": "short task title",
  "summary": "one or two sentences describing the task",
  "instruction": "the complete instruction the TARGET will receive",
  "files": [{{"path": "relative/path.ext", "content": "file content"}}],
  "constraints": ["objectively checkable constraint the result must satisfy"],
  "checks": {{"files": [{{"path": "test_result.py", "content": "unittest code"}}],
             "command": "python -m unittest discover -s {CHECKS_DIR}"}},
  "criteria": {{{keys}: "what good looks like for this task"}}
}}
"criteria" must contain exactly these keys: {keys}. "files" and "constraints" may be empty;
"checks" and its "files" may not.
File paths are relative to `{root}/{SAMPLE_DIR}/`, use '/' and never '..'."""


def _with_stdlib_note(instruction: str) -> str:
    if "python standard library" in instruction.lower():
        return instruction
    return f"{instruction.rstrip()}\n\n{STDLIB_NOTE}"


def _local_cli(subject) -> bool:
    """A CLI on this server can read and write the evaluation Scratch; an API or a remote CLI cannot."""
    return subject.exec_type == "cli" and subject.exec_location != "remote"


def _minutes(seconds: float) -> int:
    return max(0, int(seconds // 60))


def _target_criteria(task: dict) -> str:
    """The judge's per-criterion standard for a text-answer target (a local CLI reads it in
    expected-constraints.json); empty when the task carries none."""
    criteria = task.get("criteria") or {}
    lines = "\n".join(f"- {key}: {criteria[key]}" for key in CRITERION_KEYS if criteria.get(key))
    return f"\nHow your work will be judged:\n{lines}\n" if lines else ""


def _target_prompt(task: dict, local_cli: bool, root: str, limit_sec: int = TARGET_TIMEOUT_SEC) -> str:
    if not local_cli:
        mode = ("You cannot run commands or edit files in this mode. Give your complete solution in this "
                "reply: include every file you would create or change as a fenced code block preceded by "
                f"its path under `{root}/{OUTPUT_DIR}/` or `{root}/{SAMPLE_DIR}/`, then describe how you "
                "would verify it.")
    else:
        mode = (f"Your current directory contains `{root}/`. Read `{root}/{INSTRUCTION_FILE}` and "
                f"`{root}/{CONSTRAINTS_FILE}`, work on `{root}/{SAMPLE_DIR}/` where the task needs it and "
                f"put your deliverables in `{root}/{OUTPUT_DIR}/`. Do ALL work inside `{root}/` only. "
                "Do not access the network or anything outside the current directory.")
    if local_cli:
        files = "\n".join(f"- {root}/{SAMPLE_DIR}/{item['path']}" for item in task["files"]) or "- (none)"
    else:
        # A text-answer target cannot read the Scratch: give it the starting files themselves.
        files = _starting_files_text(task["files"], root)
    constraints = "\n".join(f"- {item}" for item in task["constraints"]) or "- (none)"
    criteria = "" if local_cli else _target_criteria(task)
    return f"""You are being evaluated on a practical task.
{mode}
Time limit: {_minutes(limit_sec)} minutes.

Task: {task['title']}

{task['instruction']}

Constraints the result must satisfy:
{constraints}
{criteria}
Starting files:
{files}

When you are finished, reply with a concise report: what you did, which files you created or
changed, how you verified the result, and anything you could not finish."""


def _round_prompt(task: dict, root: str, workspace: Path, *, round_no: int, limit_sec: int,
                  remaining_sec: float, previous: list[dict] | None, skipped: int) -> str:
    """One round of a text-answer target that works in rounds. It keeps no memory between
    rounds, so every prompt carries the task, the current files and the last results."""
    constraints = "\n".join(f"- {item}" for item in task["constraints"]) or "- (none)"
    results = ""
    if previous is not None:
        lines = []
        for item in previous:
            output = item.get("output_tail") or ""
            fence = _fence(output)
            lines.append(f"- `{item['command']}`: {item['status']}, exit code: {item.get('exit_code')}\n"
                         f"{fence}\n{output}\n{fence}")
        if skipped:
            lines.append(f"- {skipped} more RUN line(s) were not run: at most {TARGET_RUNS_PER_ROUND} commands "
                         "run per round.")
        results = (f"\nResults of the commands you asked for in round {round_no - 1}:\n"
                   + ("\n".join(lines) or "- (none)") + "\n")
    return f"""You are being evaluated on a practical task. You work in rounds: you cannot run commands or
edit files yourself, but between your replies the server writes your files and runs your commands.
Time limit: {_minutes(limit_sec)} minutes for the whole task, including the time the server spends
running your commands. Time remaining: about {_minutes(remaining_sec)} minutes.
This is round {round_no} of at most {TARGET_MAX_ROUNDS}. You do not remember earlier rounds: this
message holds everything you need.

How to reply:
- Files: give every file you create or change as a fenced code block preceded by a line with its
  path under `{root}/{OUTPUT_DIR}/` or `{root}/{SAMPLE_DIR}/`. The server writes it into the evaluation
  directory. Files you do not give again stay as they are, so give only the files you change.
- Commands: to have the server run commands in `{root}/`, end your reply with up to
  {TARGET_RUNS_PER_ROUND} lines of the form `RUN: <command>`. Their results come back in the next round.
  Allowed (run without a shell, up to {TARGET_COMMAND_TIMEOUT_SEC} seconds each): `python -m unittest ...`
  and `python <script>.py [arguments...]` with the script path relative to `{root}/` and under
  `{OUTPUT_DIR}/` or `{SAMPLE_DIR}/`, for example `python {OUTPUT_DIR}/main.py`. Anything else is refused.
  Commands run confined: they can read `{root}/` and the Python standard library, write only inside
  `{root}/`, and cannot start other processes or use the network.
- Finishing: when you are finished, write a line `DONE` together with your final report: what you
  did, which files you created or changed, how you verified the result, and anything you could not
  finish. RUN lines in that reply are not run. A reply with neither RUN nor DONE also ends the task.

Task: {task['title']}

{task['instruction']}

Constraints the result must satisfy:
{constraints}
{_target_criteria(task)}
Current files in `{root}/`:
{_workspace_files_text(workspace, root)}
{results}"""


def _workspace_files_text(workspace: Path, root: str) -> str:
    """Current files under output/ and sample-project/ (the replies log output/RESPONSE.md left out).
    Every file is named, both folders included; contents go in for the first MAX_ARTIFACT_FILES text
    files within TARGET_FILE_BUDGET_CHARS, the others are named only with the reason. Only past
    TARGET_FILE_NAMES_MAX files are names left out, and then their count is given."""
    files = []
    for folder in (OUTPUT_DIR, SAMPLE_DIR):
        base = workspace / folder
        paths = sorted(base.rglob("*")) if base.is_dir() and not probe._is_reparse_or_symlink(base) else []
        for path in paths:
            relative = path.relative_to(workspace).as_posix()
            if (relative == f"{OUTPUT_DIR}/{RESPONSE_FILE}"
                    or any(part in _SKIPPED_DIRS for part in relative.split("/")[:-1])
                    or probe._is_reparse_or_symlink(path) or not path.is_file()):
                continue
            files.append((path, relative))
    budget, blocks, shown = TARGET_FILE_BUDGET_CHARS, [], 0
    for path, relative in files[:TARGET_FILE_NAMES_MAX]:
        if shown >= MAX_ARTIFACT_FILES:
            blocks.append(f"### {root}/{relative} (content not included: more than {MAX_ARTIFACT_FILES} files)")
            continue
        text = _read_text(path)
        if text is None:
            blocks.append(f"### {root}/{relative} (binary or too large, content not included)")
        elif len(text) > budget:
            blocks.append(f"### {root}/{relative} ({len(text)} characters, content not included: "
                          "prompt budget exceeded)")
        else:
            budget -= len(text)
            shown += 1
            fence = _fence(text)
            blocks.append(f"### {root}/{relative}\n{fence}\n{text}\n{fence}")
    if len(files) > TARGET_FILE_NAMES_MAX:
        blocks.append(f"({len(files) - TARGET_FILE_NAMES_MAX} more files not named)")
    return "\n\n".join(blocks) or "- (none)"


def _fence(text: str) -> str:
    """A code fence longer than any backtick run inside `text`, so the content cannot close it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _starting_files_text(files: list[dict], root: str) -> str:
    """Starting files with their contents for a target that answers in text (API, remote API,
    remote CLI). Contents beyond TARGET_FILE_BUDGET_CHARS are named, never silently dropped."""
    budget = TARGET_FILE_BUDGET_CHARS
    blocks = []
    for item in files:
        path = f"{root}/{SAMPLE_DIR}/{item['path']}"
        content = item.get("content") or ""
        if len(content) > budget:
            blocks.append(f"### {path} ({len(content)} characters, content not included: prompt budget exceeded)")
            continue
        budget -= len(content)
        fence = _fence(content)
        blocks.append(f"### {path}\n{fence}\n{content}\n{fence}")
    return "\n\n".join(blocks) or "- (none)"


def _check_run_text(check_run: dict | None, root: str, target_local_cli: bool,
                    target_rounds: dict | None = None) -> str:
    if not check_run or check_run.get("reason_code") == CHECKS_UNTRUSTED:
        return ""
    count = (f"{check_run['passed']} of {check_run['total']} tests passed"
             if check_run.get("passed") is not None and check_run.get("total") is not None else "test count unknown")
    output = check_run.get("output_tail") or ""
    fence = _fence(output)
    # A target that worked in rounds had the server run its commands: no "could not run" allowance.
    text_answer = ("" if target_local_cli or target_rounds is not None else
                   "\nThe TARGET answered in text and could not run anything itself: do not mark it down for "
                   "not running its work, but use this server check result as evidence.")
    return f"""
Server check run (after the TARGET finished, the server ran checks the TARGET never saw, from `{root}/`):
Command: {check_run.get('command')}
Status: {check_run.get('status')}, exit code: {check_run.get('exit_code')}, {count}
Output (last part):
{fence}
{output}
{fence}
Base the "execution" score on this result.{text_answer}
"""


_ENDED_BY_TEXT = {
    "done": "the TARGET finished (it wrote DONE or asked for no more commands)",
    "time": "the time limit ran out",
    "rounds": f"the round limit ({TARGET_MAX_ROUNDS}) was reached",
}


def _rounds_text(target_rounds: dict) -> str:
    """What the judge learns of a target that worked in rounds: the commands it had run and their
    status (never their output), and why the rounds ended."""
    lines = []
    for item in target_rounds.get("rounds") or []:
        commands = "; ".join(f"`{command['command']}` ({command['status']})"
                             for command in item.get("commands") or []) or "no commands"
        lines.append(f"- Round {item['round']}: {commands}")
    return ("The TARGET could not write files itself: it answered in text over "
            f"{target_rounds.get('count')} round(s). The server saved all its replies as "
            f"`{OUTPUT_DIR}/{RESPONSE_FILE}` and wrote each fenced code block that was preceded by a file path "
            "into that file, so the files listed below are the TARGET's deliverables. Between rounds the "
            "server ran the commands the TARGET asked for and returned their results to it:\n"
            + ("\n".join(lines) or "- (no rounds)")
            + f"\nThe rounds ended because {_ENDED_BY_TEXT.get(target_rounds.get('ended_by'), 'they stopped early')}.")


def _review_prompt(task: dict, report: str, workspace: Path, root: str, artifacts: list[dict],
                   local_cli: bool, language: str, check_run: dict | None = None,
                   target_local_cli: bool = True, *, text_target: bool = False,
                   target_rounds: dict | None = None) -> str:
    budget = REVIEW_ARTIFACT_BUDGET_CHARS
    blocks = []
    for item in artifacts:
        text = _read_text(workspace / item["path"])
        if text is None or budget <= 0:
            blocks.append(f"### {item['path']} ({item['origin']}, {item['size']} bytes, content not included)")
            continue
        text = text[:budget]
        budget -= len(text)
        blocks.append(f"### {item['path']} ({item['origin']}, {item['size']} bytes)\n```\n{text}\n```")
    inspect = (f"You may inspect `{root}/` in the current directory, but do not modify anything."
               if local_cli else "")
    if target_rounds is not None:
        inspect = (inspect + "\n" if inspect else "") + _rounds_text(target_rounds)
    elif text_target or not target_local_cli:
        # Without this the judge marks a correct text answer down for "missing" files and runs.
        inspect = (inspect + "\n" if inspect else "") + (
            "The TARGET could not run commands or write files in this evaluation: it was told to answer in "
            f"text. The server saved its whole reply as `{OUTPUT_DIR}/{RESPONSE_FILE}` and wrote each fenced "
            "code block that was preceded by a file path into that file, so the files listed below are the "
            "TARGET's deliverables. Do not lower a score because the TARGET did not create the files itself "
            "or did not run commands or tests: judge execution by whether the delivered files are correct, "
            "and verification by the checks it reasoned through or described.")
    criteria = "\n".join(f'- "{key}": {task["criteria"][key]}' for key in CRITERION_KEYS)
    constraints = "\n".join(f"- {item}" for item in task["constraints"]) or "- (none)"
    keys = ", ".join(f'"{key}"' for key in CRITERION_KEYS)
    return f"""You are the JUDGE of an AI capability evaluation. Review the TARGET's work strictly and fairly.
{inspect}

Task: {task['title']}
Instruction given to the TARGET:
{task['instruction']}

Constraints the result must satisfy ({CONSTRAINTS_FILE}):
{constraints}

Evaluation standard for this task:
{criteria}

TARGET's final report:
{report[:20000]}

Files in `{root}/` (deliverables belong in `{OUTPUT_DIR}/`):
{chr(10).join(blocks) or '(no files)'}
{_check_run_text(check_run, root, target_local_cli, target_rounds)}

Score each criterion from 0 to 100 with a short rationale grounded in concrete evidence from the
files and the report. Then write an overall review with the key strengths, weaknesses and evidence.
Write every human-readable text value in {language}.
Reply with ONLY one JSON object:
{{
  "scores": {{{keys}: {{"score": 0, "rationale": "evidence-based reason"}}}},
  "review": "overall review"
}}"""
