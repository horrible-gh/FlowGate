// Types and constants of the Git session (gitSession.ts).
import type { ComputedRef, DeepReadonly } from 'vue'
import type { FlowAiActivity, FlowRef, ProjectGitPendingRow, ProjectGitStatus } from '@/features/project'
import type { GitSource } from './gitSource'
import type {
  GitAbortFailureSession,
  GitBadge,
  GitCardKey,
  GitChunkResolution,
  GitConflictSession,
  GitForceCleanupPreview,
  GitForceCleanupResult,
  GitFileLetter,
  GitFinalizeAction,
  GitNotice,
  GitProviders,
  GitPushFailure,
  GitReview,
  GitWindowDescriptor,
} from './types'

// Same short polling cadence as the Conversation part's AI-run polling (0033-D §4.3).
export const GIT_POLL_MS = 2500
// Files a card lists before "외 N개" (v7 mock-up: three).
export const FILE_PREVIEW = 3
export const REJECT_REASON_MAX = 4000

/** General merge review states (0033-D §3.7). Anything else on a conflict row is not a review. */
export const REVIEW_STATES: readonly string[] = ['resolved_pending_review', 're_review', 'applying', 'reconciling']
export const POLLED_REVIEW_STATES: readonly string[] = ['applying', 'reconciling']
export const APPROVE_TERMINAL: readonly string[] = ['completed', 'merged', 'pushed', 'already_applied']
export const APPROVE_APPLY_FAILED: readonly string[] = ['pre_commit_validation_failed', 'commit_creation_failed']
export const FINALIZE_ACTIONS: readonly GitFinalizeAction[] = ['merge', 'merge_only', 'push', 'commit_push']

export type LoadStatus = 'idle' | 'loading' | 'ready' | 'error'

/** The group-scoped card of the active Flow, at most one (0033-D §3.2–§3.4, §3.7). */
export type GitGroupCard = 'conflict' | 'ai' | 'review' | 'unsupported' | 'hold' | null

export interface GitHoldView {
  groupId: string
  acDocId: string | null
  stage: 1 | 2
  // The branch the apply lands on; null = the project Base is not configured.
  targetBranch: string | null
  // S1 planned action; null in stage 1 or when the group has no plan.
  action: GitFinalizeAction | null
  // Sent as git_target_branch (S1 planned target of a merge / merge_only only).
  requestTargetBranch: string | null
  blockReason: 'stage1' | 'no_plan' | 'final_approval_bound' | null
}

export interface GitDirtyView {
  stage: 1 | 2
  tracked: string[]
  // Received new-file paths; only a part of them when `truncated`.
  untracked: string[]
  truncated: boolean
  // S2 total of new files (stage 2 only).
  untrackedTotal: number | null
  // Exact number of changed files, or null when only a lower bound is known (stage 1, truncated).
  count: number | null
  // tracked + received new files: the badge's lower bound when `count` is null.
  lowerBound: number
  // New files the list does not show (stage 2, truncated).
  hiddenUntracked: number
  blockReason: 'ai_run' | 'truncated' | null
}

export interface GitState {
  projectId: string | null
  flow: FlowRef | null
  /** Write scope off (`project.git.write` refused, or a read-only Flow): commit, update, fetch, base changes. */
  readOnly: boolean
  /** Merge scope off (`project.git.merge` refused, or a read-only Flow): merging, Push, conflict handling, review. */
  mergeReadOnly: boolean
  /** The server's sentence for the refused `project.git.merge` (null: none sent, the generic wording is used). */
  mergeReason: string | null
  statusLoad: LoadStatus
  // Why the last git/status read failed: 403/404 and the like read as "unreadable".
  statusError: 'unreadable' | 'network' | null
  status: ProjectGitStatus | null
  // Bumped per applied git/status answer; tracked-file letters are kept per generation.
  statusGen: number
  ai: FlowAiActivity | null
  conflict: GitConflictSession | null
  conflictLoad: LoadStatus
  review: GitReview | null
  reviewLoad: LoadStatus
  providers: GitProviders | null
  // Tracked uncommitted file letter by path for this status generation; null = not known.
  fileStatus: Record<string, GitFileLetter | null>
  // The one action in flight (every action button is disabled meanwhile).
  busy: string | null
  // A 403 on an action: every action stays disabled (0033-D §4.5).
  forbidden: boolean
  notices: Partial<Record<GitCardKey, GitNotice>>
  commitMessage: string
  rejectOpen: boolean
  rejectReason: string
  pushFailure: GitPushFailure | null
  windows: GitWindowDescriptor[]
  // flowgate.v02gui.0004 — the AI the last [AI 해결] of this session pinned (null = server default).
  aiProviderId: string | null
  // How the last AI run on the open conflict ended while markers remained (null = none / gone).
  aiOutcome: GitAiOutcome | null
  // flowgate.v02test.0068: the Flow's open Git session as its worktree status names it (adoptOpenSession); null = none.
  openSession: GitOpenSession | null
}

/** The Flow's open Git session as worktree status names it (`session_open`): its group, id and kind. */
export interface GitOpenSession {
  groupId: string
  mergeId: number
  kind: string
}

/** Session kinds whose conflict the conflict card resolves with no git/status row of its own: 받아오기 only. A merge
 *  session always has its row (the group status), and a TR / branch / card merge is handled elsewhere. */
export const ADOPTED_SESSION_KINDS: readonly string[] = ['group_update']

/** The merge session a forced cleanup is about (default: the shown group's open conflict). */
export interface ForceCleanupTarget {
  groupId: string
  mergeId: number
}

/** An AI resolver run that ended with conflicts left: its server status and who ran it. */
export interface GitAiOutcome {
  status: string | null
  providerId: string | null
  remaining: number
}

export interface GitSession {
  readonly state: DeepReadonly<GitState>
  readonly pendingRow: ComputedRef<DeepReadonly<ProjectGitPendingRow> | null>
  readonly groupCard: ComputedRef<GitGroupCard>
  readonly holdView: ComputedRef<GitHoldView | null>
  readonly dirtyView: ComputedRef<GitDirtyView | null>
  readonly badge: ComputedRef<GitBadge | null>
  readonly workBranch: ComputedRef<string | null>
  readonly defaultProviderId: ComputedRef<string | null>
  /** the AI the picker starts on: last used here, else the project default, else the first. */
  readonly preferredProviderId: ComputedRef<string | null>
  /** False while the write scope is read-only, forbidden or another action runs. */
  readonly canAct: ComputedRef<boolean>
  /** Same for the merge scope (merge / Push / conflict handling / review): `project.git.merge`, not `project.git.write`. */
  readonly canMerge: ComputedRef<boolean>
  /** The conflicts answer for the active merge is in and says an ordinary merge (§3.2, §3.7). */
  readonly conflictActionable: ComputedRef<boolean>

  setContext(projectId: string | null, flow: FlowRef | null): void
  setReadOnly(readOnly: boolean, mergeReadOnly?: boolean, mergeReason?: string | null): void
  refresh(): Promise<void>

  startAi(card?: GitCardKey, providerId?: string | null): Promise<void>
  /** Reads the AI list the picker shows (once per project). */
  ensureProviders(): void
  /** Saves one file's chunk resolutions; true when the server accepted them. */
  resolveFile(path: string, chunks: GitChunkResolution[]): Promise<boolean>
  /** §B: closes the conflict review (merge abort) for a new approval; true when it is closed. */
  abortForReapproval(): Promise<boolean>
  abortMerge(): Promise<void>
  /**
   * flowgate.v02test.0068: aborts the Flow's open Git session that no card shows (git/status has no conflict row for it —
   * a branch merge, a graph attempt merge …), the one worktree status names with `session_open`. null = the server closed
   * it; otherwise why not (the code, and git's own reason line when it gave one). Both status reads follow.
   */
  abortOpenSession(target: ForceCleanupTarget): Promise<{ code: string; reason: string | null } | null>
  /**
   * flowgate.v02test.0068: the open session worktree status names for the shown Flow (null = none). A 받아오기 conflict
   * session git/status gave no conflict row for is shown by the conflict card all the same, so it can always be
   * resolved or aborted there; git/status is read again when that changes the card.
   */
  adoptOpenSession(open: GitOpenSession | null): void
  /**
   * (task 3): the administrator's forced cleanup of an open merge whose abort git refuses.
   * `preview` reads what it would reset (null when it cannot be read); `run` does it and true means the server closed
   * the session. `target` names another group's session (the admin list); default is the shown group's conflict.
   */
  forceCleanupPreview(target?: ForceCleanupTarget): Promise<GitForceCleanupPreview | null>
  forceCleanup(target?: ForceCleanupTarget): Promise<GitForceCleanupResult | null>
  /** The open sessions marked "정리 실패" (administrators only; [] for anyone else or when the read fails). */
  loadAbortFailures(): Promise<GitAbortFailureSession[]>
  cancelAi(): Promise<void>
  approve(): Promise<void>
  openReject(open: boolean): void
  setRejectReason(reason: string): void
  reject(): Promise<void>
  applyNow(): Promise<void>
  retryApply(): Promise<void>
  setCommitMessage(message: string): void
  commit(): Promise<void>
  revertAll(): Promise<void>
  /** Asks the server for the A/D/M letter of tracked rows actually drawn (0033-D §3.5). */
  ensureFileStatus(paths: readonly string[]): void
  loadConflicts(): Promise<void>

  openConflictWindow(title: string, path?: string | null): void
  openPushErrorWindow(title: string, groupId?: string): void
  restoreWindow(id: string): void
  closeWindow(id: string): void
  setWindowMinimized(id: string, minimized: boolean): void

  dismissNotice(card: GitCardKey): void
  dispose(): void
}

export interface GitSessionOptions {
  source?: GitSource
  /** Wait between polls; tests replace it. */
  sleep?: (ms: number) => Promise<void>
  /** Clock for the failure record; tests replace it. */
  now?: () => Date
}

/** The approve attempt a session holds; its actions renew or clear it (§4.4). */
export interface GitApproveAttempt {
  attempt: { mergeId: number; fingerprint: string; id: string } | null
}

/** A conflict resolver run owns the group. Exported: the Flow tabs judge 「AI 해결 중」 by this same rule (v02test.0066 #36-1). */
export const isResolving = (ai: FlowAiActivity | null): boolean => !!ai?.active && ai.actionScope === 'resolve_conflict'

// the AI last pinned for a conflict in a project, kept in this browser so
// the picker starts on it next time. Storage failures (private mode, quota) only lose the hint.
const LAST_PROVIDER_KEY = 'flowgate.git.conflictAi.'
export function lastProvider(projectId: string | null): string | null {
  if (!projectId) return null
  try {
    return globalThis.localStorage?.getItem(LAST_PROVIDER_KEY + projectId) ?? null
  } catch {
    return null
  }
}
export function rememberProvider(projectId: string | null, providerId: string): void {
  if (!projectId) return
  try {
    globalThis.localStorage?.setItem(LAST_PROVIDER_KEY + projectId, providerId)
  } catch {
    // the hint is optional
  }
}

// The choice that was in force right before the latest AI run of a merge started, kept per project so a failed run can fall
// back to it. startAi overwrites the remembered AI with the one being started, which would otherwise lose it.
const PRIOR_PROVIDER_KEY = 'flowgate.git.conflictAi.prior.'
export function priorProvider(projectId: string | null, mergeId: number | null): string | null {
  if (!projectId || mergeId == null) return null
  try {
    const raw = globalThis.localStorage?.getItem(PRIOR_PROVIDER_KEY + projectId) ?? ''
    const cut = raw.indexOf(':')
    return cut > 0 && raw.slice(0, cut) === String(mergeId) ? raw.slice(cut + 1) || null : null
  } catch {
    return null
  }
}
/** Each run start replaces it, so it always names the choice in force just before the latest run (not the first one). */
export function rememberPriorProvider(projectId: string | null, mergeId: number, providerId: string): void {
  if (!projectId) return
  try {
    globalThis.localStorage?.setItem(PRIOR_PROVIDER_KEY + projectId, `${mergeId}:${providerId}`)
  } catch {
    // the hint is optional
  }
}

export function conflictWindowId(groupId: string, mergeId: number): string {
  return `conflict:${groupId}:${mergeId}`
}
export const PUSH_ERROR_WINDOW_ID = 'push-error'
