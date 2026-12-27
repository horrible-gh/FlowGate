"""What a rewind that moves branches is made of: its phases, what each leaves in the journal, the shapes of what is
taken back, what is checked before it starts and why it is refused.

A work card and a chat's own commits are taken back by commits that undo them (``git_revert``); the branch goes on. A
join and a pull of the upstream branch cannot be: their merge would stay an ancestor, so joining or pulling again would
bring nothing in. For them the branch goes back to where it stood before the merge, and the later commits that stay are
laid on it again (``git merge-tree`` + ``git commit-tree``: no working tree is touched, and a conflict someone resolved
by hand stays resolved).

The values here are the contract; ``move_targets`` (``pulls``: of a pull) reads what a rewind takes back, ``move_checks``
refuses, ``replay`` and ``branch_moves`` do the Git phases and ``moved_ids`` writes the new commits into the records.
"""
from __future__ import annotations

from typing import Optional, TypedDict

from flowgate.delivery.report.repository.tr_commit_ledger import FORWARD_PULL_REASON

MOVE_KIND = "branch_move"           # ``kind`` of the plan of such an operation

# -- what is taken back ------------------------------------------------------------------------------------------------

CARD_MERGE = "card_merge"           # a card's result merged into its line: one merge commit
DIRECT_COMMIT = "direct_commit"     # a chat's own commit: one parent, one target for each commit of the card
JOIN = "join"                       # a join or the end card of a subflow: one merge commit for each line it merged
BASE_PULL = "base_pull"             # the upstream branch pulled in: one merge commit, or none (fast-forward)
TARGET_KINDS = (CARD_MERGE, DIRECT_COMMIT, JOIN, BASE_PULL)
REVERTED_KINDS = (CARD_MERGE, DIRECT_COMMIT)
MOVED_KINDS = (JOIN, BASE_PULL)
# ``integration_reason`` of a pull's attempt that made no merge commit. Its commit is the upstream's own, so it is an
# ancestor of the upstream branch from the start: that alone does not tell that the Flow was merged.
FAST_FORWARD_REASON = FORWARD_PULL_REASON


class LineMerge(TypedDict):
    """One merge commit of a join."""
    commit_sha: str
    parent_commit: str              # the merge's first parent
    line_tip: str                   # its second parent: where the line's branch is made again
    line_no: int
    source_node_key: str            # the last card of that line


class Target(TypedDict, total=False):
    """One thing to take back, as the journal's ``started`` entry holds it."""
    kind: str                       # TARGET_KINDS
    node_key: str
    attempt_id: str
    branch: str                     # the branch the commits are on: the Flow branch or a line branch
    line_no: int
    commit_sha: str                 # the commit on that branch; of a join its last merge; of a fast-forward the new tip
    parent_commit: str              # where the branch stood before it (of a join: before its first merge)
    result_commit: Optional[str]    # CARD_MERGE: the second parent, the card's own result
    source_commit: str              # BASE_PULL: the upstream commit pulled in
    merges: list[LineMerge]         # JOIN only, oldest first; a line that was merged already has none
    fast_forward: bool              # BASE_PULL: no merge commit was made, ``commit_sha`` is ``source_commit``


# Beside its ``targets`` and ``moves`` the plan of a branch move holds ``drop`` (the commits taken out) and ``upstream``
# (commits whose history is the upstream branch's): a pull that stays keeps its upstream commit as it is, also when that
# commit holds the one a pull taken out only moved the branch forward to.


class Move(TypedDict, total=False):
    """One branch of the operation."""
    branch: str
    line_no: int
    old_tip: Optional[str]          # None: the branch was deleted and is made again
    start_tip: str                  # what is laid again: the old tip, or where a deleted branch ended
    new_tip: Optional[str]          # known from ``replayed`` on
    backup_ref: Optional[str]       # None with no old tip


# -- the phases, in order ----------------------------------------------------------------------------------------------
# A phase is one function, so that a test can stop between any two. ``STATUS_OF_PHASE`` is the journal entry written at
# the end of a phase; a phase without one is repeated after a server stop, which changes nothing it already did.
#
# A replayed commit is named by everything ``git commit-tree`` puts in it, so each input is given, none left to the
# server's environment: the tree, the new parents, the original's message, author name, author email, author date and
# committer date (both with their time zone), ``-c i18n.commitEncoding=UTF-8``, and the committer
# ``FlowGate <flowgate@localhost>``. The original's committer is not copied: ``infra.git.command._run_git`` sets that
# identity for every commit the app makes. Once ``replayed`` is written its map is the truth: a recovery uses the
# commits it names and never computes them again.

CHECK, START, BACK_UP, REPLAY, MOVE = "check", "start", "back_up", "replay", "move"
REVERT, RECORD, CLEAN_UP, RESTORE = "revert", "record", "clean_up", "restore"
PHASES = (CHECK, START, BACK_UP, REPLAY, MOVE, REVERT, RECORD, CLEAN_UP)
REPLAYED, MOVED = "replayed", "moved"          # beside the statuses of ``journal``; both leave the operation unfinished
STATUS_OF_PHASE = {START: "started", REPLAY: REPLAYED, MOVE: MOVED, REVERT: "git_applied", RECORD: "completed",
                   RESTORE: "blocked"}

# -- refusals before anything is written -------------------------------------------------------------------------------
# Beside those of ``impact`` (run_not_idle, executions_in_progress, integrations_in_progress, merge_conflict_open,
# previous_operation_incomplete, gate_jobs_in_progress) and reflection_unrecorded / reflection_unavailable.

ALREADY_PUBLISHED = "already_published"                     # merged into the target branch or pushed
CHAT_AI_ACTIVE = "chat_ai_active"
WORKTREE_DIRTY = "worktree_dirty"                           # with ``paths``
GATE_DECISION_RESERVED = "gate_decision_reserved"
CHECKS_IN_PROGRESS = "checks_in_progress"                   # self-check, test or command runs
GIT_JOBS_IN_PROGRESS = "git_jobs_in_progress"               # with ``jobs``; a card still to be made counts
APPROVAL_IN_PROGRESS = "approval_in_progress"
ATTEMPT_WORKSPACE_OPEN = "attempt_workspace_open"
WORK_SLOT_RELEASED = "work_slot_released"
WORKSPACE_JOB_FAILED = "workspace_job_failed"
WORK_BASE_UNSETTLED = "work_base_unsettled"
COMMITS_UNVERIFIED = "commits_unverified"                   # not the shape of its kind, or not on its branch
LINE_TIP_MISSING = "line_tip_missing"
REFUSALS = (ALREADY_PUBLISHED, CHAT_AI_ACTIVE, WORKTREE_DIRTY, GATE_DECISION_RESERVED, CHECKS_IN_PROGRESS,
            GIT_JOBS_IN_PROGRESS, APPROVAL_IN_PROGRESS, ATTEMPT_WORKSPACE_OPEN, WORK_SLOT_RELEASED,
            WORKSPACE_JOB_FAILED, WORK_BASE_UNSETTLED, COMMITS_UNVERIFIED, LINE_TIP_MISSING)
