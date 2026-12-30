// Types and constants of the Group worktree session (gitWorktreeSession.ts).
import type { ComputedRef, DeepReadonly } from 'vue'
import type { FlowChangeEntry, ProjectGitStatus } from '@/features/project'
import type { GitExecution, GitExecutionScope } from './gitExecution'
import type { GitSession } from './gitSession'
import type { GitSource, GitWorktreeSource } from './gitSource'
import type {
  GitCenterDiffRefresh,
  ManualMergeTarget,
  ManualMergeView,
  MergeResultRow,
  MergeRollbackResult,
  MergeRollbackView,
  MergeResultsView,
  WorktreeNotice,
  WorktreeSelection,
  WorktreeStatus,
} from './types'
import type { WorktreeFilter, WorktreeFolderMode, WorktreeSectionView } from './worktreeList'
import type { WorktreeButton, WorktreeReason } from './worktreeReasons'

/** The server's normalized commit subject maximum (COMMIT_SUBJECT_MAX) in characters, not UTF-16 units; the server decides. */
export const WORKTREE_MESSAGE_MAX = 200
/** An AI draft in my commit message style: a subject, a blank line and a body (the server's limits). */
export const WORKTREE_STYLED_MESSAGE_MAX = WORKTREE_MESSAGE_MAX + 2 + 5000

/**
 * server events after which the worktree area reads again (refresh:
 * E1 / E8 / E10). An AI run of the Flow (a card worker or a chat run) changes working files with no
 * Git action of this panel, so without them the area kept the E1 answer read before the run — e.g.
 * "Changed files 0" over 16 uncommitted files. `ai_invoke_finished` is any run of the group ending;
 * `chat_run_changes` is a chat run's changed-file record stored (finalize). The subscriber also
 * reads again on a stream reconnect, when events may have been missed.
 */
export const WORKTREE_REFRESH_EVENTS: readonly string[] = ['ai_invoke_finished', 'chat_run_changes']

export type Load = 'idle' | 'loading' | 'ready' | 'error'

/**
 * Where a notice line is drawn: under the changed-files header, under the commit line, in the
 * Base apply body (merge / Fetch) or in the follow-up push part.
 */
export type WorktreeNoticeArea = 'files' | 'commit' | 'apply' | 'push'

/** The inline pane of the Base apply body (`Status` / `Diff`); one at a time. */
export type WorktreeInfoPane = 'status' | 'diff'

// Refusals after which the list on screen may be wrong: E1 is read again (never the request).
export const REREAD_CODES: readonly string[] = [
  'path_not_changed',
  'new_path_use_remove',
  'existing_path_use_revert',
  'nothing_staged',
]

export const SESSION_CARDS: readonly string[] = ['conflict', 'ai', 'review', 'unsupported']

export interface WorktreeSuggestion {
  // The staged snapshot the draft was made from.
  indexToken: string | null
  inputTruncated: boolean
  // Written in my commit message style: it may have several lines, and they are kept.
  styled?: true
}

export interface WorktreeState {
  execution: GitExecution | null
  status: WorktreeStatus | null
  statusLoad: Load
  // Why the last E1 read failed: network keeps the last answer, forbidden / failed show a line.
  statusError: 'network' | 'forbidden' | 'failed' | null
  // E8 — the judgment for `mergeTarget` (null = not read, or voided until the new one comes).
  merge: ManualMergeView | null
  mergeTarget: string | null
  // The target list survives a voided judgment so the selector stays.
  mergeTargets: ManualMergeTarget[]
  mergeLoad: Load
  // E10
  results: MergeResultsView | null
  resultsLoad: Load
  // The default AI of the project (§3-5 rank 12); null = none or not read.
  providerId: string | null
  // The one worktree action in flight (stage / unstage / revert / remove / commit / suggest).
  busy: string | null
  // A 403 on a worktree request: every write stays disabled for the session.
  forbidden: boolean
  filesOpen: boolean
  searchOpen: boolean
  menuOpen: boolean
  lockOpen: boolean
  search: string
  filter: WorktreeFilter
  folderMode: WorktreeFolderMode
  folderToggles: Record<string, boolean>
  limits: Record<string, number>
  selected: string[]
  message: string
  suggestion: WorktreeSuggestion | null
  notices: Partial<Record<WorktreeNoticeArea, WorktreeNotice>>
  // ── Base apply ──
  applyOpen: boolean
  // `After merge Push`: unchecked at first, kept while the Flow stays (§3-4(3)).
  pushAfterMerge: boolean
  infoPane: WorktreeInfoPane | null
  // The E8 / E10 numbers of the answers on screen: a confirm dialog fixes them (⑥).
  mergeSeq: number
  resultsSeq: number
  // The `Diff` pane list with the target it was read for (⑦); null while none is on screen. Its
  // search and pages are the `Diff` tab's own screen state.
  targetList: WorktreeTargetList | null
  targetListLoad: Load
  // The follow-up push row picked when there are two or more; null = the newest.
  pushChoice: number | null
  // The E10 row an `already_recorded` refusal points at.
  highlightMergeId: number | null
  // §3-4(4-1): after a refused merge + push the re-read judgment of the target decides the line.
  rejectHint: 'pending' | 'recovery' | 'rewound' | null
  // ── Flow work base ──
  // The server's effective work base of the current Flow; null while unread, reading, failed or
  // when the server has none (shown as `—`). Never the project base, never an earlier answer.
  workBase: string | null
  workBaseLoad: Load
}

/** The `/changes?base=` list of the `Diff` pane and the target it was read for. */
export interface WorktreeTargetList {
  target: string
  changes: FlowChangeEntry[]
}

/** The context an action was asked in: project, Flow group and the session generation (①). */
export interface WorktreeTicket {
  projectId: string
  groupId: string
  generation: number
}

/**
 * What a commit confirm dialog showed: its count and the E1 index token sent with the commit,
 * and the context it was opened in.
 */
export interface WorktreeCommitSnapshot {
  count: number
  indexToken: string | null
  message: string
  // The message is an AI draft in my commit message style.
  styled?: true
  ticket: WorktreeTicket
}

/**
 * What a merge confirm dialog showed and fixes (⑥): the target, the E8 answer it was made from,
 * its commit count and recovery flag, and whether it pushes.
 */
export interface WorktreeMergeSnapshot {
  target: string
  e8Seq: number
  ahead: number
  recovery: boolean
  push: boolean
  ticket: WorktreeTicket
}

/** What a follow-up push confirm dialog showed and fixes: the record, its commit, the E10 answer. */
export interface WorktreePushSnapshot {
  mergeId: number
  mergeCommit: string
  target: string
  isProjectBase: boolean
  e10Seq: number
  ticket: WorktreeTicket
}

/** The one-word state of the folded Base apply header (§3-4(1)); null = nothing to say. */
export interface WorktreeApplySummary {
  kind: 'merging' | 'conflict' | 'remote_pending' | 'checking' | 'ahead' | 'recovery' | 'nothing' | 'unknown'
  n?: number
}

export interface GitWorktreeSession {
  readonly state: DeepReadonly<WorktreeState>
  /** §3-1 row 6: Git is confirmed on, a Flow is active and the source has a worktree. */
  readonly gateOpen: ComputedRef<boolean>
  readonly sections: ComputedRef<WorktreeSectionView[]>
  readonly hiddenStaged: ComputedRef<number>
  readonly reasons: ComputedRef<Record<WorktreeButton, WorktreeReason>>
  /** The draft was made from another Stage than the one shown now. */
  readonly suggestionStale: ComputedRef<boolean>
  /** `counts.changed` for the tab badge; null while the area is hidden or unread (§3-8). */
  readonly changedCount: ComputedRef<number | null>
  /** The folded Base apply header word (§3-4(1)). */
  readonly applySummary: ComputedRef<WorktreeApplySummary | null>
  /** E10 rows a follow-up push may send (newest first) and the one it would send now. */
  readonly pushCandidates: ComputedRef<DeepReadonly<MergeResultRow>[]>
  readonly pushRow: ComputedRef<DeepReadonly<MergeResultRow> | null>
  /** The 0033 session's git/status (Base remote state for the `Status` pane and the push dialog). */
  readonly projectGit: ComputedRef<DeepReadonly<ProjectGitStatus> | null>

  clearExecution(): void
  execute(scope: GitExecutionScope, selection?: WorktreeSelection, resume?: boolean, commitRemaining?: boolean): Promise<void>
  updateFromBase(): Promise<void>
  reconstruct(): Promise<void>
  previewRollback(target: string | null): Promise<MergeRollbackView>
  rollbackMerge(target: string | null, expectedLocalTip: string): Promise<MergeRollbackResult>
  refresh(): void
  /** The current context while the gate is open; null otherwise. */
  ticket(): WorktreeTicket | null
  /** Still the same project, Flow and generation, gate open, not disposed (reactive). */
  isCurrent(ticket: WorktreeTicket): boolean
  toggleFiles(): void
  toggleSearch(): void
  toggleMenu(): void
  toggleLock(): void
  setSearch(search: string): void
  setFilter(filter: WorktreeFilter): void
  setFolderMode(mode: WorktreeFolderMode): void
  toggleFolder(folder: string, open: boolean): void
  showMore(key: string): void
  setSelected(path: string, selected: boolean): void
  toggleSelectAll(): void
  /** the folder checkbox: checks / unchecks these paths (selectable ones only). */
  selectPaths(paths: readonly string[], selected: boolean): void
  clearSelection(): void

  stagePath(path: string): Promise<void>
  unstagePath(path: string): Promise<void>
  stageSelected(): Promise<void>
  unstageSelected(): Promise<void>
  stageAll(): Promise<void>
  unstageAll(): Promise<void>
  /** With a ticket (a confirm dialog), nothing is sent unless it is still current. */
  revert(path: string, ticket?: WorktreeTicket | null): Promise<void>
  remove(path: string, ticket?: WorktreeTicket | null): Promise<void>
  setMessage(message: string): void
  commitSnapshot(): WorktreeCommitSnapshot | null
  commit(snapshot: WorktreeCommitSnapshot): Promise<void>
  suggest(ticket?: WorktreeTicket | null): Promise<void>
  dismissNotice(area: WorktreeNoticeArea): void

  // ── Base apply ──
  toggleApply(): void
  /** ⑤: the old judgment goes at once, the new target is read; ⑦ ⑧ follow. */
  setMergeTarget(target: string): void
  setPushAfterMerge(push: boolean): void
  toggleInfo(pane: WorktreeInfoPane): void
  setPushChoice(mergeId: number): void
  mergeSnapshot(): WorktreeMergeSnapshot | null
  /** Sends nothing unless the context and the judgment the dialog showed are still on screen. */
  merge(snapshot: WorktreeMergeSnapshot): Promise<void>
  pushSnapshot(): WorktreePushSnapshot | null
  pushResult(snapshot: WorktreePushSnapshot): Promise<void>
  fetchRemote(): Promise<void>
  /**
   * (D row 3): the header / Git refresh, an external refresh or the Git tab
   * activated again read the Flow work base again. The value empties until the answer; a read
   * already running for the same context and generation is shared. Nothing while the gate is
   * closed. E1 order, the E8 target and open confirm tickets are left as they are.
   */
  refreshWorkBase(): Promise<void>
  dispose(): void
}

export interface GitWorktreeSessionOptions {
  git: GitSession
  source?: GitSource
  /** `git-center-diff-refresh`: the panel hands it to its Center Diff — the `Diff` tab detail. */
  onCenterDiffRefresh?: (request: GitCenterDiffRefresh) => void
}

/**
 * the Flow work base read running for one context: project, Flow and the
 * work-base generation (bumped on every context / gate change, see `wbGen`).
 */
export interface WorkBaseRequest {
  projectId: string
  groupId: string
  generation: number
  seq: number
  promise: Promise<void>
}

export const fingerprint = (status: WorktreeStatus | null) => (status ? `${status.worktreeToken ?? ''}|${status.head ?? ''}` : null)

/** The counters and flags a session shares with its reads, execution and work-base parts. */
export interface WorktreeMarks {
  disposed: boolean
  gen: number
  e1Seq: number
  appliedSeq: number
  e8Seq: number
  e10Seq: number
  listSeq: number
  rejectFrom: number
  targetChosen: boolean
}

/** What the parts of a session read from it. */
export interface WorktreeCore {
  git: GitSession
  options: GitWorktreeSessionOptions
  state: WorktreeState
  marks: WorktreeMarks
  src(): GitSource
  wsrc(): GitWorktreeSource | null
  projectId(): string | null
  groupId(): string | null
  gateOpen: ComputedRef<boolean>
}

export type WorktreeWrite = <T>(
  area: WorktreeNoticeArea,
  key: string,
  send: (wt: GitWorktreeSource, gid: string) => Promise<T>,
  apply: (result: T, seq: number) => void,
  held?: WorktreeTicket | null,
  fail?: (error: unknown) => void,
) => Promise<void>
