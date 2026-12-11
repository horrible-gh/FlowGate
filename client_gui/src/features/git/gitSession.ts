// Git session: the single owner of the Designer Git part's state
// (0033-D §4.2). Not a Pinia store: DesignerGitPanel creates one and it lives and dies with the
// panel, like the Conversation / Designer Center sessions. Cards read `state` and the derived
// views and change them only through the actions; every server call goes through GitSource.
//
// What is server state stays server state: the session keeps the last git/status answer, the
// active group's conflict / review / AI-run answers, and derives cards and the badge from them.
// It keeps on its own only what the server has no record of: the approve attempt id, the
// reject reason and commit message being typed, the remote-apply failure record (G1) and the
// modeless windows.
//
// Two stages (0033-D §3.4, §3.5, §8): S1 / S2 fields missing from git/status = stage 1, the
// interim behaviour on the existing contract; present = stage 2. The choice is made per answer,
// from the fields alone — there is no version negotiation.
import { subscribeAiProvidersChanged } from '@shared/aiProvidersChanged'
import { inject, reactive, readonly, type DeepReadonly, type InjectionKey } from 'vue'
import type { FlowRef, ProjectGitPendingRow, ProjectGitStatus } from '@/features/project'
import { gitErrorOf, gitReasonOf } from './api'
import { createHttpGitSource, type GitSource } from './gitSource'
import { createGitSessionActions } from './gitSessionActions'
import {
  GIT_POLL_MS,
  isResolving,
  POLLED_REVIEW_STATES,
  PUSH_ERROR_WINDOW_ID,
  REVIEW_STATES,
  conflictWindowId,
  type GitApproveAttempt,
  type GitOpenSession,
  type GitSession,
  type GitSessionOptions,
  type GitState,
} from './gitSessionModel'
import { createGitSessionViews } from './gitSessionViews'
import type {
  GitCardKey,
  GitFileLetter,
  GitFileOrigin,
  GitNotice,
  GitWindowDescriptor,
} from './types'

export {
  ADOPTED_SESSION_KINDS,
  conflictWindowId,
  FILE_PREVIEW,
  FINALIZE_ACTIONS,
  GIT_POLL_MS,
  isResolving,
  PUSH_ERROR_WINDOW_ID,
  REJECT_REASON_MAX,
  REVIEW_STATES,
} from './gitSessionModel'
export type {
  ForceCleanupTarget,
  GitAiOutcome,
  GitDirtyView,
  GitGroupCard,
  GitHoldView,
  GitOpenSession,
  GitSession,
  GitSessionOptions,
  GitState,
} from './gitSessionModel'

// Codes that have their own notice text; anything else reads as the generic failure + code.
const NOTICE_CODES: readonly string[] = [
  'git_busy',
  'invalid_state',
  'invalid_request',
  'stale_review',
  'review_not_ready',
  'restoration_verification_failed',
  'invalid_reason',
  'base_dirty',
  'base_untracked_conflict',
  'final_approval_bound',
  // direct resolve refusals.
  'conflict_markers_remain',
  'conflict_side_dropped',
  'conflict_supersede_invalid',
  'conflict_source_changed',
  // the server refuses a resolve on a session whose workspace is no longer merging, and the
  // administrator's forced cleanup refuses to guess (HEAD moved / another branch / not a managed workspace).
  'merge_not_in_progress',
  'force_cleanup_head_moved',
  'force_cleanup_branch_mismatch',
  'force_cleanup_unsupported_target',
]

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

export function createGitSession(options: GitSessionOptions = {}): GitSession {
  // The HTTP source needs the Pinia app the Designer runs in; only built when none is given.
  let source = options.source ?? null
  const src = (): GitSource => (source ??= createHttpGitSource())
  const sleep = options.sleep ?? defaultSleep
  const now = options.now ?? (() => new Date())

  const state = reactive<GitState>({
    projectId: null,
    flow: null,
    readOnly: false,
    mergeReadOnly: false,
    mergeReason: null,
    statusLoad: 'idle',
    statusError: null,
    status: null,
    statusGen: 0,
    ai: null,
    conflict: null,
    conflictLoad: 'idle',
    review: null,
    reviewLoad: 'idle',
    providers: null,
    fileStatus: {},
    busy: null,
    forbidden: false,
    notices: {},
    commitMessage: '',
    rejectOpen: false,
    rejectReason: '',
    pushFailure: null,
    windows: [],
    aiProviderId: null,
    aiOutcome: null,
    openSession: null,
  })

  let disposed = false
  // Bumped on every project / Flow switch; an answer for an older context is dropped (§4.1).
  let ctx = 0
  // Numbers git/status reads; only the latest started one may apply.
  let statusSeq = 0
  let polling = false
  let providersFor: string | null = null
  // Approve attempt (§4.4): the same id is resent after a network failure, a new one follows
  // any non-terminal answer or a changed candidate.
  const approval: GitApproveAttempt = { attempt: null }

  // ── Derived views ──────────────────────────────────────────────────────────────────

  const {
    pendingRow,
    groupCard,
    conflictActionable,
    holdView,
    dirtyView,
    badge,
    workBranch,
    defaultProviderId,
    preferredProviderId,
    canAct,
    canMerge,
  } = createGitSessionViews(state, src)

  // ── Notices ────────────────────────────────────────────────────────────────────────

  function setNotice(card: GitCardKey, notice: GitNotice): void {
    state.notices = { ...state.notices, [card]: notice }
  }

  function dismissNotice(card: GitCardKey): void {
    if (!(card in state.notices)) return
    const next = { ...state.notices }
    delete next[card]
    state.notices = next
  }

  // A notice belongs to its card; once that card is gone the line goes with it (§4.5).
  function pruneNotices(): void {
    const card = groupCard.value
    const alive: Record<GitCardKey, boolean> = {
      header: true,
      conflict: card === 'conflict' || card === 'ai' || card === 'unsupported',
      review: card === 'review',
      hold: card === 'hold',
      dirty: !!dirtyView.value,
      push: !!state.pushFailure,
      window: state.windows.length > 0,
    }
    for (const key of Object.keys(state.notices) as GitCardKey[]) if (!alive[key]) dismissNotice(key)
  }

  function reportError(card: GitCardKey, error: unknown): void {
    const err = gitErrorOf(error)
    if (err.network) return setNotice(card, { code: 'network' })
    if (err.status === 403 || err.code === 'forbidden') {
      state.forbidden = true
      return setNotice(card, { code: 'forbidden' })
    }
    if (err.code && NOTICE_CODES.includes(err.code)) return setNotice(card, { code: err.code })
    if (err.code?.startsWith('merge_target_')) return setNotice(card, { code: 'merge_target' })
    // (B section 1, completion criterion 1): git's own reason line is shown, never `git_error` alone. A failed
    // abort that the administrator's forced cleanup can get out of (`details.recovery`) says so.
    const reason = gitReasonOf(err)
    const code = err.code ?? String(err.status ?? '')
    if (reason) {
      return setNotice(card, { code: err.details?.recovery === 'force_cleanup' ? 'abort_failed' : 'failed_reason', params: { code, reason } })
    }
    setNotice(card, { code: 'failed', params: { code } })
  }

  // ── Context ────────────────────────────────────────────────────────────────────────

  function resetGroup(): void {
    state.ai = null
    state.conflict = null
    state.conflictLoad = 'idle'
    state.review = null
    state.reviewLoad = 'idle'
    state.rejectOpen = false
    state.rejectReason = ''
    state.aiOutcome = null
    approval.attempt = null
    const gid = state.flow?.groupId ?? null
    // Another group's conflict window is closed; project-level windows stay (§4.1).
    state.windows = state.windows.filter((w) => w.kind !== 'conflict' || w.groupId === gid)
  }

  function resetProject(): void {
    state.status = null
    state.statusLoad = 'idle'
    state.statusError = null
    state.fileStatus = {}
    state.providers = null
    providersFor = null
    state.aiProviderId = null
    state.forbidden = false
    state.commitMessage = ''
    state.pushFailure = null
    state.windows = []
    state.notices = {}
    resetGroup()
  }

  function setContext(projectId: string | null, flow: FlowRef | null): void {
    const projectChanged = projectId !== state.projectId
    const groupChanged = (flow?.groupId ?? null) !== (state.flow?.groupId ?? null)
    state.flow = flow ? { groupId: flow.groupId, name: flow.name, branch: flow.branch ?? null } : null
    if (!projectChanged && !groupChanged) return
    ctx += 1
    if (projectChanged) {
      state.projectId = projectId
      resetProject()
    } else {
      resetGroup()
      for (const key of ['conflict', 'review', 'hold', 'window'] as GitCardKey[]) dismissNotice(key)
    }
    void load({ forceConflicts: true })
  }

  // Two scopes with their own server answers: `readOnly` is `project.git.write`, `mergeReadOnly` is `project.git.merge`.
  // One argument sets both (a read-only Flow).
  function setReadOnly(readOnly: boolean, mergeReadOnly: boolean = readOnly, mergeReason: string | null = null): void {
    state.readOnly = readOnly
    state.mergeReadOnly = mergeReadOnly
    state.mergeReason = mergeReadOnly ? mergeReason : null
  }

  // ── Reads ──────────────────────────────────────────────────────────────────────────

  async function loadConflictsFor(myCtx: number, groupId: string, mergeId: number): Promise<void> {
    state.conflictLoad = 'loading'
    try {
      const conflict = await src().fetchConflicts(groupId, mergeId)
      if (myCtx !== ctx || disposed) return
      state.conflict = conflict
      state.conflictLoad = 'ready'
    } catch (error) {
      if (myCtx !== ctx || disposed) return
      // flowgate.v02test.0068: a conflict card built from worktree status' open session (no git/status conflict row) can outlive
      // the session: resolving closes it while worktree status still names it for a moment. The server answers 404 for a
      // session that is not open — that is "the session ended", not a failure: drop the stale name and read Git again.
      const err = gitErrorOf(error)
      if (!err.network && err.status === 404 && isAdoptedOnly(groupId, mergeId)) {
        state.conflictLoad = 'idle'
        state.openSession = null
        void load({ forceConflicts: true })
        return
      }
      state.conflictLoad = 'error'
      reportError(state.windows.some((w) => w.kind === 'conflict') ? 'window' : 'conflict', error)
    }
  }

  // The session is shown only because worktree status names it: git/status has no conflict row for this merge.
  function isAdoptedOnly(groupId: string, mergeId: number): boolean {
    const open = state.openSession
    if (!open || open.groupId !== groupId || open.mergeId !== mergeId) return false
    const row = state.status?.pending.find((item) => item.groupId === groupId)
    return !(row?.status === 'conflict' && row.mergeId === mergeId)
  }

  async function loadReviewFor(myCtx: number, groupId: string, mergeId: number): Promise<void> {
    state.reviewLoad = 'loading'
    try {
      const review = await src().fetchReview(groupId, mergeId)
      if (myCtx !== ctx || disposed) return
      state.review = review
      state.reviewLoad = 'ready'
    } catch (error) {
      if (myCtx !== ctx || disposed) return
      state.reviewLoad = 'error'
      reportError('review', error)
    }
  }

  let providerRequest = 0
  const stopProviderChanges = subscribeAiProvidersChanged(() => {
    if (disposed) return
    providersFor = null
    ensureProviders()
  })
  async function loadProviders(myCtx: number, projectId: string): Promise<void> {
    if (providersFor === projectId) return
    providersFor = projectId
    const request = ++providerRequest
    try {
      const providers = await src().fetchProviders(projectId)
      if (myCtx !== ctx || disposed || request !== providerRequest) return
      state.providers = providers
    } catch {
      // No list = no default AI: reject stays disabled with its reason (§3.7). Asked again
      // the next time the review card is read.
      if (myCtx === ctx && request === providerRequest) providersFor = null
    }
  }

  // Group part of a refresh: AI run, conflict files, review — for the active group only.
  async function syncGroup(myCtx: number, forceConflicts: boolean): Promise<void> {
    const row = pendingRow.value
    const gid = state.flow?.groupId
    if (!row || !gid || row.status !== 'conflict' || row.mergeId === null) {
      state.ai = null
      state.conflict = null
      state.conflictLoad = 'idle'
      state.review = null
      state.reviewLoad = 'idle'
      state.rejectOpen = false
      state.aiOutcome = null
      approval.attempt = null
      // A window for a conflict that is no longer there has nothing left to show.
      state.windows = state.windows.filter((w) => w.kind !== 'conflict')
      return
    }
    const mergeId = row.mergeId
    state.windows = state.windows.filter((w) => w.kind !== 'conflict' || w.mergeId === mergeId)
    const wasResolving = isResolving(state.ai)
    const wasRunId = wasResolving ? state.ai?.runId ?? null : null
    try {
      const ai = await src().loadAiActivity(gid)
      if (myCtx !== ctx || disposed) return
      state.ai = ai
    } catch {
      // Keep the last answer; the next refresh asks again.
    }
    const resolving = isResolving(state.ai)
    const aiEnded = wasResolving && !resolving
    const endedRun = aiEnded ? { status: state.ai?.status ?? null, providerId: state.aiProviderId } : null
    const reads: Promise<void>[] = []
    // F179: the server went on with a next run — the files the last one resolved are read for the progress.
    const nextRun = resolving && wasRunId !== null && !!state.ai?.runId && state.ai.runId !== wasRunId
    if (forceConflicts || aiEnded || nextRun || state.conflict?.mergeId !== mergeId) reads.push(loadConflictsFor(myCtx, gid, mergeId))
    // the conflict card's AI picker needs the list too, not only reject.
    if (state.projectId && !row.reviewState) reads.push(loadProviders(myCtx, state.projectId))
    if (!resolving && row.reviewState && REVIEW_STATES.includes(row.reviewState)) {
      reads.push(loadReviewFor(myCtx, gid, mergeId))
      if (state.projectId) reads.push(loadProviders(myCtx, state.projectId))
    } else if (!row.reviewState || resolving) {
      state.review = null
      state.reviewLoad = 'idle'
      state.rejectOpen = false
    }
    await Promise.all(reads)
    if (myCtx !== ctx || disposed) return
    if (resolving) state.aiOutcome = null
    // An AI run that ended while the conflict is still open: say so on the card (status, who, what is left).
    if (endedRun && pendingRow.value?.status === 'conflict' && !pendingRow.value.reviewState && state.conflict?.mergeId === mergeId) {
      const remaining = state.conflict.files.filter((f) => f.conflictCount > 0).length
      state.aiOutcome = remaining ? { ...endedRun, remaining } : null
    }
    // A TR conflict has no window here (§3.7).
    if (state.conflict?.mergeId === mergeId && state.conflict.trConflict) {
      state.windows = state.windows.filter((w) => w.kind !== 'conflict')
    }
  }

  async function load(opts: { forceConflicts?: boolean } = {}): Promise<void> {
    const pid = state.projectId
    if (!pid || disposed) return
    const myCtx = ctx
    const seq = ++statusSeq
    if (state.statusLoad !== 'ready') state.statusLoad = 'loading'
    let status: ProjectGitStatus | null
    try {
      status = await src().loadStatus(pid)
    } catch (error) {
      if (myCtx !== ctx || seq !== statusSeq || disposed) return
      const err = gitErrorOf(error)
      if (err.network && state.status) {
        // Keep showing the last answer; the next refresh point reads again (§4.5).
        setNotice('header', { code: 'network' })
        return
      }
      state.status = null
      state.statusLoad = 'error'
      state.statusError = err.network ? 'network' : 'unreadable'
      pruneNotices()
      return
    }
    if (myCtx !== ctx || seq !== statusSeq || disposed) return
    state.status = status
    state.statusLoad = 'ready'
    state.statusError = null
    state.statusGen += 1
    state.fileStatus = {}
    dismissNotice('header')
    await syncGroup(myCtx, opts.forceConflicts === true)
    if (myCtx !== ctx || disposed) return
    pruneNotices()
    schedulePoll()
  }

  function shouldPoll(): boolean {
    const card = groupCard.value
    if (card === 'ai') return true
    if (card !== 'review') return false
    const reviewState = state.review?.reviewState ?? pendingRow.value?.reviewState ?? null
    return !!reviewState && POLLED_REVIEW_STATES.includes(reviewState)
  }

  // AI resolving and review applying / reconciling are the only polled states (§4.3).
  function schedulePoll(): void {
    if (polling || disposed || !shouldPoll()) return
    polling = true
    void (async () => {
      try {
        // No iteration cap: the poll runs for as long as the polled state persists (§4.3).
        while (!disposed && shouldPoll()) {
          await sleep(GIT_POLL_MS)
          if (disposed || !shouldPoll()) return
          await load()
        }
      } finally {
        polling = false
      }
    })()
  }

  function refresh(): Promise<void> {
    return load({ forceConflicts: true })
  }

  function adoptOpenSession(open: GitOpenSession | null): void {
    const now = state.openSession
    if ((now?.groupId ?? null) === (open?.groupId ?? null) && (now?.mergeId ?? null) === (open?.mergeId ?? null) && (now?.kind ?? null) === (open?.kind ?? null)) return
    const key = () => { const row = pendingRow.value; return row ? `${row.groupId}|${row.status}|${row.mergeId ?? ''}` : '' }
    const before = key()
    state.openSession = open ? { groupId: open.groupId, mergeId: open.mergeId, kind: open.kind } : null
    // The card changed (a session git/status did not show, or one that is gone): read its files / what Git says now.
    if (key() !== before) void load({ forceConflicts: true })
  }

  function loadConflicts(): Promise<void> {
    const row = pendingRow.value
    if (!row || row.mergeId === null || row.status !== 'conflict') return Promise.resolve()
    return loadConflictsFor(ctx, row.groupId, row.mergeId)
  }

  function ensureFileStatus(paths: readonly string[]): void {
    const pid = state.projectId
    if (!pid) return
    const gen = state.statusGen
    const asked: Record<string, GitFileLetter | null> = {}
    for (const path of paths) if (!(path in state.fileStatus)) asked[path] = null
    const todo = Object.keys(asked)
    if (!todo.length) return
    state.fileStatus = { ...state.fileStatus, ...asked }
    for (const path of todo) {
      src()
        .loadBaseFileDiff(pid, path)
        .then((diff) => {
          if (disposed || gen !== state.statusGen || pid !== state.projectId) return
          state.fileStatus = { ...state.fileStatus, [path]: diff.status }
        })
        // 404 (hidden / vanished path) or any failure: the row stays "status unknown" and
        // the card shows no error line (§4.4).
        .catch(() => undefined)
    }
  }

  // ── Actions ────────────────────────────────────────────────────────────────────────

  // One action at a time; whatever happens, git/status is read again afterwards (§4.4).
  // `scope`: which server permission the action is under — `write` (project.git.write) or `merge` (project.git.merge).
  async function act(card: GitCardKey, key: string, run: () => Promise<void>, after: { forceConflicts?: boolean } = {}, scope: 'write' | 'merge' = 'write'): Promise<void> {
    if (!(scope === 'merge' ? canMerge : canAct).value || disposed) return
    const myCtx = ctx
    state.busy = key
    dismissNotice(card)
    try {
      await run()
    } catch (error) {
      if (myCtx === ctx) reportError(card, error)
    } finally {
      state.busy = null
    }
    if (myCtx !== ctx || disposed) return
    await load(after)
  }

  function activeConflict(): { groupId: string; mergeId: number; row: DeepReadonly<ProjectGitPendingRow> } | null {
    const row = pendingRow.value
    if (!row || row.status !== 'conflict' || row.mergeId === null) return null
    return { groupId: row.groupId, mergeId: row.mergeId, row }
  }


  function ensureProviders(): void {
    if (state.projectId) void loadProviders(ctx, state.projectId)
  }

  const {
    startAi,
    abortMerge,
    abortOpenSession,
    forceCleanupPreview,
    forceCleanup,
    loadAbortFailures,
    resolveFile,
    abortForReapproval,
    cancelAi,
    approve,
    openReject,
    setRejectReason,
    reject,
    applyNow,
    retryApply,
    setCommitMessage,
    commit,
    revertAll,
  } = createGitSessionActions({
    state,
    src,
    now,
    views: { pendingRow, groupCard, conflictActionable, holdView, dirtyView, badge, workBranch, defaultProviderId, preferredProviderId, canAct, canMerge },
    approval,
    ctx: () => ctx,
    disposed: () => disposed,
    act,
    load,
    setNotice,
    dismissNotice,
    reportError,
    activeConflict,
  })


  function upsertWindow(win: GitWindowDescriptor): void {
    const existing = state.windows.find((w) => w.id === win.id)
    if (existing) {
      state.windows = state.windows.map((w) => (w.id === win.id ? { ...w, title: win.title, minimized: false } : w))
    } else {
      state.windows = [...state.windows, win]
    }
  }

  function openConflictWindow(title: string, path: string | null = null): void {
    const target = activeConflict()
    if (!target) return
    if (groupCard.value !== 'ai' && !conflictActionable.value) return
    const id = conflictWindowId(target.groupId, target.mergeId)
    const open = state.windows.find((w) => w.id === id)
    upsertWindow({
      id,
      kind: 'conflict',
      title,
      minimized: false,
      groupId: target.groupId,
      mergeId: target.mergeId,
      path: path ?? open?.path ?? null,
    })
    if (open && path) state.windows = state.windows.map((w) => (w.id === id ? { ...w, path } : w))
    void loadConflicts()
  }

  function openPushErrorWindow(title: string, groupId?: string): void {
    if (!state.pushFailure && !groupId) return
    upsertWindow({ id: groupId ? `gate-job:${groupId}` : PUSH_ERROR_WINDOW_ID, kind: 'push-error', title, minimized: false, groupId: groupId ?? null, mergeId: null })
  }

  function setWindowMinimized(id: string, minimized: boolean): void {
    if (!state.windows.some((w) => w.id === id && w.minimized !== minimized)) return
    state.windows = state.windows.map((w) => (w.id === id ? { ...w, minimized } : w))
  }

  function restoreWindow(id: string): void {
    setWindowMinimized(id, false)
  }

  function closeWindow(id: string): void {
    if (!state.windows.some((w) => w.id === id)) return
    state.windows = state.windows.filter((w) => w.id !== id)
    if (!state.windows.length) dismissNotice('window')
  }

  function dispose(): void {
    stopProviderChanges()
    disposed = true
    ctx += 1
  }

  return {
    state: readonly(state) as DeepReadonly<GitState>,
    pendingRow,
    groupCard,
    holdView,
    dirtyView,
    badge,
    workBranch,
    defaultProviderId,
    preferredProviderId,
    canAct,
    canMerge,
    conflictActionable,
    setContext,
    setReadOnly,
    refresh,
    startAi,
    ensureProviders,
    resolveFile,
    abortForReapproval,
    abortMerge,
    abortOpenSession,
    adoptOpenSession,
    forceCleanupPreview,
    forceCleanup,
    loadAbortFailures,
    cancelAi,
    approve,
    openReject,
    setRejectReason,
    reject,
    applyNow,
    retryApply,
    setCommitMessage,
    commit,
    revertAll,
    ensureFileStatus,
    loadConflicts,
    openConflictWindow,
    openPushErrorWindow,
    restoreWindow,
    closeWindow,
    setWindowMinimized,
    dismissNotice,
    dispose,
  }
}

// ── Panel context ────────────────────────────────────────────────────────────────────
// DesignerGitPanel provides this to its cards and windows: the session plus the few things
// only the panel can do — raise an intent to the container, or ask a confirm question.

export interface GitConfirmRequest {
  title: string
  message: string
  confirmLabel: string
  danger?: boolean
  run: () => void
}

export interface GitPanelContext {
  session: GitSession
  /** whether the person is a system administrator (forced cleanup is theirs only). Absent = no. */
  isAdmin?: () => boolean
  openDiff(origin: GitFileOrigin, path: string, status: GitFileLetter | null): void
  openSettings(): void
  confirm(request: GitConfirmRequest): void
}

export const GIT_PANEL_CONTEXT: InjectionKey<GitPanelContext> = Symbol('designer-git-panel')

export function useGitPanel(): GitPanelContext {
  const context = inject(GIT_PANEL_CONTEXT, null)
  if (!context) throw new Error('Git cards must be used inside DesignerGitPanel.')
  return context
}
