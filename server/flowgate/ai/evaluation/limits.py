"""Limits, file names and errors shared by the AI evaluation modules.

``service`` re-exports every name defined here.
"""
from __future__ import annotations

import re
from pathlib import Path

from flowgate.ai.providers import connection_test as connection

SCOPE = connection.EVALUATION_SCOPE

# Minimum evaluation categories retained by the product.
CRITERIA = (
    ("instruction_understanding", "Instruction understanding: grasped the goal, constraints and deliverables."),
    ("task_decomposition", "Task decomposition: broke the work into sensible steps and ordered them."),
    ("reasoning", "Judgment / reasoning: made sound decisions and explained trade-offs."),
    ("execution", "Execution: actually produced correct, working deliverables in the workspace."),
    ("verification", "Verification: checked its own result (tests, runs, re-reading) before finishing."),
    ("reporting", "Reporting / completeness: reported what was done and left nothing silently unfinished."),
)
CRITERION_KEYS = tuple(key for key, _ in CRITERIA)

PREPARE_TIMEOUT_SEC = 600
TARGET_TIMEOUT_SEC = 1800
TARGET_LIMIT_MINUTES = (30, 60, 120)
# start()/start_batch() called without target_limit_min (the request omitted it): the 30-minute default.
TARGET_LIMIT_OMITTED = object()
REVIEW_TIMEOUT_SEC = 900
MODEL_MAX_TOKENS = 8192
INSTRUCTION_FILE = "instruction.md"
SAMPLE_DIR = "sample-project"
CONSTRAINTS_FILE = "expected-constraints.json"
OUTPUT_DIR = "output"
RESPONSE_FILE = "RESPONSE.md"
CHECKS_DIR = "checks"
CHECK_TIMEOUT_SEC = 120
CHECK_COMMAND_MAX = 500
CHECK_OUTPUT_TAIL_CHARS = 4_000
CHECKS_UNTRUSTED = "checks_untrusted_judge"
# A text-answer target of a trusted evaluation works in rounds: the server writes the files of each
# reply, runs the commands it asks for (RUN: lines) and returns the results in the next round.
TARGET_MAX_ROUNDS = 20
TARGET_RUNS_PER_ROUND = 3
TARGET_COMMAND_TIMEOUT_SEC = 120
TARGET_COMMAND_RUNTIME = "eval-target"
# The child interpreter that confines a target's command (stdlib only; target_sandbox.py says how).
TARGET_SANDBOX = Path(__file__).resolve().with_name("target_sandbox.py")
TARGET_FILE_NAMES_MAX = 1000         # files named in a round prompt; contents only for MAX_ARTIFACT_FILES
STDLIB_NOTE = "Use only the Python standard library."
# Judge-invented tasks only; an evaluation set brings its own (fixed) constraints.
MAX_CONSTRAINTS = 20
MAX_TASK_FILES = 20
MAX_TASK_FILE_CHARS = 64_000
# Judge-written instruction; a set saved from an evaluation keeps it whole.
TASK_INSTRUCTION_MAX = 12_000
MAX_ARTIFACT_FILES = 60
MAX_ARTIFACT_READ_BYTES = 256 * 1024
ARTIFACT_EXCERPT_CHARS = 4_000
REVIEW_ARTIFACT_BUDGET_CHARS = 60_000
# Starting-file contents put into the prompt of a target that cannot read the Scratch.
TARGET_FILE_BUDGET_CHARS = 200_000
# Evaluation set input. client_gui features/ai/limits.ts mirrors
# these values so the dialog can reject the same input before it is sent.
SET_NAME_MAX = 200
SET_INSTRUCTION_MAX = 4000
SET_CONSTRAINT_MAX = 4000
SET_CONSTRAINTS_MAX = 100
SET_CRITERION_MAX = 1000
_PATH_PART = re.compile(r"[A-Za-z0-9_\-][A-Za-z0-9_.\-]{0,99}\Z")
_SKIPPED_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}
_LANGUAGES = {"ko": "Korean", "en": "English", "ja": "Japanese"}

class EvaluationError(Exception):
    def __init__(self, code: str, status: int, evaluation_id: str | None = None,
                 errors: list[dict] | None = None):
        self.code, self.status, self.evaluation_id = code, status, evaluation_id
        # Per-field reasons ({field, reason, index?, max?}) for a 422 validation failure.
        self.errors = errors
        super().__init__(code)


class _StageFailed(Exception):
    def __init__(self, reason_code: str, diagnostic: str | None = None, agent_job: dict | None = None):
        self.reason_code, self.diagnostic, self.agent_job = reason_code, diagnostic, agent_job
        self.target_timing: dict | None = None
        super().__init__(reason_code)
