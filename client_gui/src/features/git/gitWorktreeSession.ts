// Group worktree session: the single owner of the Git tab's worktree area
// (0066 D#2 §2-2). Not a Pinia store: DesignerGitPanel creates one beside its 0033 Git session and
// both live and die with the panel. Kept apart from gitSession on purpose — the Base checkout card
// (commit / revertAll / commitMessage there) and the Group worktree never share a state (§2-1).
//
// It only reads the 0033 session (context, read-only, git/status, busy, the group card) and never
// changes it. Every server call goes through GitSource.worktree (E1–E12); the screen changes only
// from what an answer says, and an answer applies only while it is still the one asked for:
//   ① a generation per project / Flow / gate opening drops every older answer — reads and
//     writes alike, a success as much as a refusal: a late answer of another context changes
//     no state, notice, selection, message or dependent read,
//   ② E1 reads and E2–E6 writes share one sequence: an older status never covers a newer one,
//   ③ reads asked for while a write runs are held and sent once after it,
//   ④ E8 answers are tied to the target and the number they were asked with.
// A new status fingerprint (worktree token or HEAD) makes what depends on it read again (§3-2-3).
// A confirm dialog is bound to the context it was opened in (a ticket): it is dropped when that
// context goes and never sends to another one.
//
// adds the Base apply part (⑤–⑨, merge–Fetch): choosing a merge target
// voids the old judgment at once (⑤) and closes a target comparison Center Diff (⑧); the `Diff`
// pane list is tied to the target it was read for (⑦); a merge / follow-up push confirm fixes the
// judgment it showed and sends nothing once another one is on screen (⑥); E10 keeps its latest
// answer only (⑨). A merge, follow-up push or Fetch reads git/status and E1 / E8 / E10 again and
// never repeats itself; after a refused push the re-read judgment decides the hint (§3-4(4-1)).
//
// (D) makes it the one owner of the active Flow's work base (the
// server's `effectiveWorkBaseRef`) the Git header and status tab show, with its read state. It is
// read through GitWorktreeSource.loadWorkBase when the gate opens for a context and on
// refreshWorkBase(); never on render, a window / tab change, an E1 / E8 re-read or polling. Its
// context is watched synchronously (not with the batched context watcher): every project / Flow /
// gate change voids the value and the running read at once, A → B → A within one turn too.
import { subscribeAiProvidersChanged } from '@shared/aiProvidersChanged'
import { effectScope, inject, reactive, readonly, ref, watch, type DeepReadonly, type InjectionKey } from 'vue'
import { worktreeErrorOf } from './api'
import type { GitCenterDiffSession } from './gitCenterDiff'
import { createHttpGitSource, type GitSource, type GitWorktreeSource } from './gitSource'
import type { GitConfirmRequest } from './gitSession'
import {
  REREAD_CODES,
  type GitWorktreeSession,
  type GitWorktreeSessionOptions,
  type WorktreeCore,
  type WorktreeInfoPane,
  type WorktreeMarks,
  type WorktreeMergeSnapshot,
  type WorktreeNoticeArea,
  type WorktreePushSnapshot,
  type WorktreeState,
  type WorktreeTicket,
} from './gitWorktreeModel'
import type { ManualMergeResult, WorktreeNotice } from './types'
import { nothingToMerge } from './mergeNeed'
import { createWorktreeExecution } from './worktreeExecution'
import { createWorktreeFileActions } from './worktreeFileActions'
import type { WorktreeButton } from './worktreeReasons'
import { createWorktreeReads } from './worktreeReads'
import { createWorktreeScreen } from './worktreeScreen'
import { createWorktreeViews } from './worktreeViews'
import { createWorktreeWorkBase } from './worktreeWorkBase'

export { WORKTREE_MESSAGE_MAX, WORKTREE_REFRESH_EVENTS } from './gitWorktreeModel'
export type {
  GitWorktreeSession,
  GitWorktreeSessionOptions,
  WorktreeApplySummary,
  WorktreeCommitSnapshot,
  WorktreeInfoPane,
  WorktreeMergeSnapshot,
  WorktreeNoticeArea,
  WorktreePushSnapshot,
  WorktreeState,
  WorktreeSuggestion,
  WorktreeTargetList,
  WorktreeTicket,
} from './gitWorktreeModel'

// Refusal codes with their own notice text (gui.git.worktree.notice.*); others read "failed".
export const WORKTREE_NOTICE_CODES: readonly string[] = [
  'worktree_changed',
  'path_protected',
  'path_not_changed',
  'new_path_use_remove',
  'existing_path_use_revert',
  'staged_protected_paths',
  'index_entry_unsupported',
  'commit_message_required',
  'invalid_request',
  'nothing_staged',
  'suggestion_in_progress',
  'ai_timeout',
  'ai_failed',
  'ai_invalid_response',
  'git_busy',
  'invalid_state',
  'ownership_unavailable',
]

// Merge / follow-up push / Fetch refusals with their own notice text (the earlier implementation, ).
export const APPLY_NOTICE_CODES: readonly string[] = [
  'graph_execution_active',
  'merge_conflict_open',
  'approval_retry_pending',
  'recovery_required',
  'invalid_state',
  'git_busy',
  'git_error',
  'git_unavailable',
]

export function createGitWorktreeSession(options: GitWorktreeSessionOptions): GitWorktreeSession {
  const git = options.git
  let source = options.source ?? null
  const src = (): GitSource => (source ??= createHttpGitSource())
  const wsrc = (): GitWorktreeSource | null => src().worktree ?? null

  const state = reactive<WorktreeState>({
    execution: null,
    status: null,
    statusLoad: 'idle',
    statusError: null,
    merge: null,
    mergeTarget: null,
    mergeTargets: [],
    mergeLoad: 'idle',
    results: null,
    resultsLoad: 'idle',
    providerId: null,
    busy: null,
    forbidden: false,
    filesOpen: false,
    searchOpen: false,
    menuOpen: false,
    lockOpen: false,
    search: '',
    filter: 'all',
    folderMode: 'default',
    folderToggles: {},
    limits: {},
    selected: [],
    message: '',
    suggestion: null,
    notices: {},
    applyOpen: false,
    pushAfterMerge: false,
    infoPane: null,
    mergeSeq: 0,
    resultsSeq: 0,
    targetList: null,
    targetListLoad: 'idle',
    pushChoice: null,
    highlightMergeId: null,
    rejectHint: null,
    workBase: null,
    workBaseLoad: 'idle',
  })

  const marks: WorktreeMarks = {
    disposed: false,
    // ① Bumped per project / Flow switch, whenever the gate closes and on dispose. `generation`
    // mirrors it so a held ticket (an open dialog) sees the change.
    gen: 0,
    // ② One sequence for E1 reads and E2–E6 writes; the status of an older number never applies.
    e1Seq: 0,
    appliedSeq: 0,
    // ④ The latest E8 / E10 request; only its answer applies.
    e8Seq: 0,
    e10Seq: 0,
    // ⑦ The latest `Diff` pane list request.
    listSeq: 0,
    // §3-4(4-1): E8 answers asked after this number settle the hint of a refused merge push.
    rejectFrom: 0,
    // A merge target a person chose (the first default-target answer must not override it).
    targetChosen: false,
  }
  const generation = ref(0)
  function nextGeneration(): void {
    marks.gen += 1
    generation.value = marks.gen
  }
  let providersFor: string | null = null

  const projectId = () => git.state.projectId
  const groupId = () => git.state.flow?.groupId ?? null

  const {
    gateOpen,
    sections,
    hiddenStaged,
    pushCandidates,
    pushRow,
    reasons,
    applySummary,
    projectGit,
    suggestionStale,
    changedCount,
  } = createWorktreeViews(git, state, wsrc)
  const core: WorktreeCore = { git, options, state, marks, src, wsrc, projectId, groupId, gateOpen }
  const { pendingReads, applyAfter, flushReads, requestReads } = createWorktreeReads(core)
  const { stopExecutionPoll, readExecution, execute, reconstruct, updateFromBase, previewRollback, rollbackMerge } = createWorktreeExecution(core, {
    ticket,
    isCurrent,
    reportError,
    setNotice,
    afterRemote,
    write,
    noticeCodes: WORKTREE_NOTICE_CODES,
  })
  const { voidWorkBase, queueWorkBaseRead, readWorkBase } = createWorktreeWorkBase(core)
  const {
    toggleFiles,
    toggleSearch,
    toggleMenu,
    toggleLock,
    setSearch,
    setFilter,
    setFolderMode,
    toggleFolder,
    showMore,
    setSelected,
    toggleSelectAll,
    selectPaths,
    clearSelection,
    setMessage,
    toggleApply,
    setPushAfterMerge,
  } = createWorktreeScreen(state)
  const allowed = (button: WorktreeButton) => !reasons.value[button].disabled
  const {
    stagePath,
    unstagePath,
    stageSelected,
    unstageSelected,
    stageAll,
    unstageAll,
    revert,
    remove,
    commitSnapshot,
    commit,
    suggest,
  } = createWorktreeFileActions(state, { write, applyAfter, setNotice, ticket, isCurrent, allowed })

  // ── Notices ────────────────────────────────────────────────────────────────────────

  function setNotice(area: WorktreeNoticeArea, notice: WorktreeNotice): void {
    state.notices = { ...state.notices, [area]: notice }
  }

  function dismissNotice(area: WorktreeNoticeArea): void {
    if (!(area in state.notices)) return
    const next = { ...state.notices }
    delete next[area]
    state.notices = next
  }

  // A refusal shows its code (never the server text); a 403 locks every write (§3-5 rank 2).
  function reportError(area: WorktreeNoticeArea, error: unknown): void {
    const err = worktreeErrorOf(error)
    if (err.network) return setNotice(area, { code: 'network', tone: 'error' })
    if (err.httpStatus === 403 || err.code === 'forbidden') {
      state.forbidden = true
      return setNotice(area, { code: 'forbidden', tone: 'error' })
    }
    const code = err.code ?? ''
    const known = WORKTREE_NOTICE_CODES.includes(code)
    const notice: WorktreeNotice = known
      ? { code, tone: 'error' }
      : { code: 'failed', tone: 'error', params: { code: code || String(err.httpStatus ?? ''), ...(err.details.cause ? { cause: err.details.cause } : {}) } }
    if (code === 'staged_protected_paths') notice.link = 'unstage_all'
    setNotice(area, notice)
    if (err.httpStatus === 409 || REREAD_CODES.includes(code)) requestReads({ e1: true })
  }

  // ── Context and gate ───────────────────────────────────────────────────────────────

  function clearServer(): void {
    stopExecutionPoll()
    nextGeneration()
    marks.appliedSeq = 0
    pendingReads.e1 = pendingReads.e8 = pendingReads.e10 = pendingReads.list = false
    state.status = null
    state.statusLoad = 'idle'
    state.statusError = null
    state.merge = null
    state.mergeTargets = []
    state.mergeLoad = 'idle'
    state.mergeSeq = 0
    state.results = null
    state.resultsLoad = 'idle'
    state.resultsSeq = 0
    state.targetList = null
    state.targetListLoad = 'idle'
    state.pushChoice = null
    state.highlightMergeId = null
    state.rejectHint = null
    state.busy = null
    state.selected = []
    state.notices = {}
    state.execution = null
  }

  // A project / Flow switch: every screen state goes back to its first look (§3-2-1).
  function resetAll(projectChanged: boolean): void {
    clearServer()
    state.filesOpen = false
    state.searchOpen = false
    state.menuOpen = false
    state.lockOpen = false
    state.search = ''
    state.filter = 'all'
    state.folderMode = 'default'
    state.folderToggles = {}
    state.limits = {}
    state.message = ''
    state.suggestion = null
    state.mergeTarget = null
    marks.targetChosen = false
    state.applyOpen = false
    state.pushAfterMerge = false
    state.infoPane = null
    if (projectChanged) {
      state.forbidden = false
      state.providerId = null
      providersFor = null
    }
  }


  let providerRequest = 0
  const stopProviderChanges = subscribeAiProvidersChanged(() => {
    if (marks.disposed) return
    providersFor = null
    void loadProviders()
  })
  async function loadProviders(): Promise<void> {
    const pid = projectId()
    if (!pid || providersFor === pid) return
    providersFor = pid
    const request = ++providerRequest
    try {
      const providers = await src().fetchProviders(pid)
      if (marks.disposed || projectId() !== pid || request !== providerRequest) return
      const id = providers.defaultProviderId
      state.providerId = id && providers.providerIds.includes(id) ? id : null
    } catch {
      // No list = no default AI (rank 12); asked again on the next gate opening.
      if (projectId() === pid && request === providerRequest) providersFor = null
    }
  }

  function refresh(): void {
    if (gateOpen.value) void readExecution()
    if (gateOpen.value) requestReads({ e1: true, e8: true, e10: true, list: state.infoPane === 'diff' })
  }

  // ── Tickets: the context a dialog was opened in ────────────────────────────────────

  function ticket(): WorktreeTicket | null {
    const pid = projectId()
    const gid = groupId()
    if (marks.disposed || !gateOpen.value || !pid || !gid) return null
    return { projectId: pid, groupId: gid, generation: generation.value }
  }

  function isCurrent(held: WorktreeTicket): boolean {
    return (
      generation.value === held.generation &&
      gateOpen.value &&
      !marks.disposed &&
      projectId() === held.projectId &&
      groupId() === held.groupId
    )
  }

  // ── Watchers: context, gate and the 0033 session ───────────────────────────────────

  const scope = effectScope(true)
  scope.run(() => {
    let lastProject: string | null = null
    watch(
      () => [projectId(), groupId(), gateOpen.value] as const,
      ([pid, gid, open], previous) => {
        const [prevPid, prevGid, prevOpen] = previous ?? [null, null, false]
        const contextChanged = pid !== prevPid || gid !== prevGid
        if (contextChanged) resetAll(pid !== lastProject)
        else if (prevOpen && !open) clearServer()
        lastProject = pid
        if (open && (contextChanged || !prevOpen)) {
          requestReads({ e1: true, e8: true, e10: true })
          void loadProviders()
          void readExecution()
        }
      },
      { immediate: true },
    )
    // (D): the work base follows every change of its context as it
    // happens — a batched watcher would miss A → B → A or a closed gate before it runs. Each
    // change voids the value and the running read; an open gate reads its context once.
    watch(
      () => (gateOpen.value ? `${projectId()}\u0000${groupId()}` : null),
      (key) => {
        voidWorkBase()
        if (key !== null) queueWorkBaseRead()
      },
      { immediate: true, flush: 'sync' },
    )
    // A 0033 action ended (busy back to null): the workspace may have changed (§3-2-1).
    watch(
      () => git.state.busy,
      (busy, previous) => {
        if (previous && !busy) refresh()
      },
    )
    // The group's pending row (0033 polling) changed its state: read once more.
    watch(
      () => {
        const row = git.pendingRow.value
        return row ? `${row.status}|${row.reviewState ?? ''}|${row.mergeId ?? ''}` : ''
      },
      () => refresh(),
    )
  })

  // ── Actions ────────────────────────────────────────────────────────────────────────

  // One worktree action at a time; no write while the 0033 session runs one either (§3-3).
  // `send` only asks the server; `apply` is what its answer changes on screen. An answer that
  // comes back after a project / Flow switch, a closed gate or dispose (another generation, ①)
  // is not applied: no status, notice, selection, message, draft or dependent read follows it.
  // A ticket (a confirm dialog) must still be current, or nothing is sent at all.
  // `fail` replaces the common refusal handling (the merge / push / Fetch ones read more again).
  async function write<T>(
    area: WorktreeNoticeArea,
    key: string,
    send: (wt: GitWorktreeSource, gid: string) => Promise<T>,
    apply: (result: T, seq: number) => void,
    held?: WorktreeTicket | null,
    fail?: (error: unknown) => void,
  ): Promise<void> {
    const wt = wsrc()
    const gid = groupId()
    if (!wt || !gid || marks.disposed || !gateOpen.value || state.busy || git.state.busy) return
    if (held && !isCurrent(held)) return
    const myGen = marks.gen
    const current = () => myGen === marks.gen && !marks.disposed
    const seq = ++marks.e1Seq
    state.busy = key
    dismissNotice(area)
    try {
      const result = await send(wt, gid)
      if (current()) apply(result, seq)
    } catch (error) {
      if (current()) (fail ?? ((e: unknown) => reportError(area, e)))(error)
    } finally {
      if (myGen === marks.gen) state.busy = null
    }
    if (current()) flushReads()
  }

  // ── Base apply ─────────────────────────────────────────────────────────

  function setMergeTarget(target: string): void {
    if (!gateOpen.value || target === state.mergeTarget) return
    if (!state.mergeTargets.some((t) => t.name === target && t.eligible)) return
    marks.targetChosen = true
    state.mergeTarget = target
    // ⑤ The old target's judgment leaves at once: "확인 중" until the new one is in.
    state.merge = null
    state.mergeLoad = 'loading'
    state.rejectHint = null
    // ⑦ An open `Diff` pane drops the old list now and reads the new target.
    if (state.infoPane === 'diff') {
      state.targetList = null
      state.targetListLoad = 'loading'
    }
    // ⑧ A Center Diff opened from the comparison list closes; a worktree file diff stays.
    const gid = groupId()
    if (gid) options.onCenterDiffRefresh?.({ groupId: gid, closeCompare: true })
    requestReads({ e8: true, list: state.infoPane === 'diff' })
  }


  // One pane at a time; opening `Diff` reads the chosen target's list.
  function toggleInfo(pane: WorktreeInfoPane): void {
    state.infoPane = state.infoPane === pane ? null : pane
    if (state.infoPane === 'diff') requestReads({ list: true })
  }

  function setPushChoice(mergeId: number): void {
    if (pushCandidates.value.some((r) => r.mergeId === mergeId)) state.pushChoice = mergeId
  }

  // A merge, push or Fetch moved Git outside the worktree: git/status (0033) and our reads again.
  function afterRemote(reads: { e1?: boolean; e8?: boolean; e10?: boolean }): void {
    void git.refresh()
    requestReads({ ...reads, list: !!reads.e8 && state.infoPane === 'diff' })
  }

  /** What the merge dialog shows and fixes (⑥); null when the merge cannot go now. */
  function mergeSnapshot(): WorktreeMergeSnapshot | null {
    const held = ticket()
    const view = state.merge
    const target = state.mergeTarget
    if (!held || !view || !target || state.mergeLoad !== 'ready' || !allowed('merge')) return null
    return {
      target,
      e8Seq: state.mergeSeq,
      ahead: nothingToMerge(view) ? 0 : view.aheadOfTarget ?? 0,
      recovery: view.recovery,
      push: state.pushAfterMerge,
      ticket: held,
    }
  }

  function mergedNotice(result: ManualMergeResult, target: string): WorktreeNotice {
    const params = { target: result.targetBranch ?? target }
    if (result.recovered) return { code: result.pushed ? 'recovered_pushed' : 'recovered', params }
    return { code: result.pushed ? 'merged_pushed' : 'merged', params }
  }

  // E9 with the target the dialog fixed. Merged: the area stays (worktree kept) and reads again;
  // conflict: the 0033 conflict card takes over through git/status.
  function merge(snapshot: WorktreeMergeSnapshot): Promise<void> {
    if (!isCurrent(snapshot.ticket)) return Promise.resolve()
    // ⑥ Another judgment on screen than the one the dialog showed: nothing is sent.
    if (state.mergeTarget !== snapshot.target || state.mergeLoad !== 'ready' || state.mergeSeq !== snapshot.e8Seq) {
      setNotice('apply', { code: 'judgment_changed', tone: 'error' })
      return Promise.resolve()
    }
    if (!allowed('merge')) return Promise.resolve()
    state.rejectHint = null
    state.highlightMergeId = null
    return write(
      'apply',
      'merge',
      (wt, gid) => wt.manualMerge(gid, snapshot.target, snapshot.push),
      (result) => {
        setNotice('apply', result.status === 'conflict' ? { code: 'merge_conflict' } : mergedNotice(result, snapshot.target))
        afterRemote({ e1: true, e8: true, e10: true })
      },
      snapshot.ticket,
      mergeFailed,
    )
  }

  // §3-4(4): one notice per refusal, what may have moved is read again, nothing is resent.
  function mergeFailed(error: unknown): void {
    const err = worktreeErrorOf(error)
    const code = err.code ?? ''
    const d = err.details
    if (err.network || err.httpStatus === 403 || code === 'forbidden') return reportError('apply', error)
    if (code === 'push_rejected') {
      // New merge rewound or an unpushed merge kept: only the re-read judgment can tell (4-1).
      setNotice('apply', { code: 'merge_push_rejected', tone: 'error' })
      state.rejectHint = 'pending'
      marks.rejectFrom = marks.e8Seq
      return afterRemote({ e1: true, e8: true, e10: true })
    }
    if (code === 'nothing_to_merge') {
      if (d.reason === 'already_recorded') {
        setNotice('apply', { code: 'already_recorded' })
        state.highlightMergeId = d.mergeId
        if (d.mergeId !== null) state.pushChoice = d.mergeId
      } else {
        setNotice('apply', { code: d.reason === 'target_synced_contains' ? 'target_synced_contains' : 'nothing_to_merge' })
      }
      return requestReads({ e8: true, e10: true })
    }
    if (code === 'uncommitted_changes') {
      const params = { n: d.count ?? 0, protected: d.protectedUncommitted ?? 0 }
      setNotice('apply', { code: params.protected > 0 ? 'uncommitted_protected' : 'uncommitted_changes', tone: 'error', params })
      return requestReads({ e1: true, e8: true })
    }
    if (code === 'git_busy' && d.jobId) {
      // Queued behind another Git job: the result shows on a refresh, never by sending again.
      setNotice('apply', { code: 'queued' })
      return requestReads({ e8: true, e10: true })
    }
    if (code.startsWith('merge_target_')) {
      setNotice('apply', { code: 'merge_target_unavailable', tone: 'error', params: { code } })
      return requestReads({ e8: true })
    }
    applyFailed('apply', err.code, err.httpStatus)
    if (err.httpStatus === 409) requestReads({ e1: true, e8: true })
  }

  // A refusal with its own apply text, else "failed ({code})".
  function applyFailed(area: WorktreeNoticeArea, code: string | null, httpStatus: number | null): void {
    const known = !!code && (APPLY_NOTICE_CODES.includes(code) || WORKTREE_NOTICE_CODES.includes(code))
    setNotice(
      area,
      known
        ? { code: code as string, tone: 'error' }
        : { code: 'failed', tone: 'error', params: { code: code || String(httpStatus ?? '') } },
    )
  }

  /** What the follow-up push dialog shows and fixes; null when no row can be pushed now. */
  function pushSnapshot(): WorktreePushSnapshot | null {
    const held = ticket()
    const row = pushRow.value
    if (!held || !row?.mergeCommit || !allowed('push')) return null
    return {
      mergeId: row.mergeId,
      mergeCommit: row.mergeCommit,
      target: row.target.targetBranch,
      isProjectBase: row.target.isProjectBase,
      e10Seq: state.resultsSeq,
      ticket: held,
    }
  }

  // E11 with the record the dialog fixed: never a branch name, never another row.
  function pushResult(snapshot: WorktreePushSnapshot): Promise<void> {
    if (!isCurrent(snapshot.ticket)) return Promise.resolve()
    const row = state.results?.results.find((r) => r.mergeId === snapshot.mergeId)
    if (state.resultsSeq !== snapshot.e10Seq || row?.mergeCommit !== snapshot.mergeCommit || !row.pushAvailable) {
      setNotice('push', { code: 'push_changed', tone: 'error' })
      return Promise.resolve()
    }
    if (!allowed('push')) return Promise.resolve()
    return write(
      'push',
      'push',
      (wt, gid) => wt.pushMergeResult(gid, snapshot.mergeId, snapshot.mergeCommit),
      (result) => {
        const params = { target: result.targetBranch ?? snapshot.target }
        setNotice('push', { code: result.alreadyPublished ? 'already_published' : 'pushed', params })
        state.highlightMergeId = null
        afterRemote({ e10: true })
      },
      snapshot.ticket,
      pushFailed,
    )
  }

  // §3-4(5): a moved record reads E10 again and is never swapped for another row.
  function pushFailed(error: unknown): void {
    const err = worktreeErrorOf(error)
    const code = err.code ?? ''
    if (err.network || err.httpStatus === 403 || code === 'forbidden') return reportError('push', error)
    if (code === 'stale_target' || code === 'merge_target_moved' || code === 'merge_result_missing') {
      setNotice('push', { code: 'record_changed', tone: 'error' })
    } else if (code === 'push_rejected') {
      // E11 never rewinds the target: the merge result stays.
      setNotice('push', { code: 'push_rejected_kept', tone: 'error' })
    } else if (code === 'git_busy' && err.details.jobId) {
      setNotice('push', { code: 'queued' })
    } else {
      applyFailed('push', err.code, err.httpStatus)
    }
    requestReads({ e10: true })
  }

  // E12 only: remote-tracking refs; no Pull, no merge, no working file changes (§3-4(6)).
  function fetchRemote(): Promise<void> {
    const pid = projectId()
    if (!pid || !allowed('fetch')) return Promise.resolve()
    return write(
      'apply',
      'fetch',
      (wt, gid) => wt.fetchRefs(pid, gid),
      () => {
        setNotice('apply', { code: 'fetched' })
        afterRemote({ e8: true, e10: true })
      },
      null,
      (error) => {
        const err = worktreeErrorOf(error)
        if (err.network || err.httpStatus === 403 || err.code === 'forbidden') return reportError('apply', error)
        applyFailed('apply', err.code, err.httpStatus)
      },
    )
  }

  function dispose(): void {
    stopProviderChanges()
    stopExecutionPoll()
    marks.disposed = true
    nextGeneration()
    voidWorkBase()
    scope.stop()
  }

  return {
    state: readonly(state) as DeepReadonly<WorktreeState>,
    gateOpen,
    sections,
    hiddenStaged,
    reasons,
    suggestionStale,
    changedCount,
    applySummary,
    pushCandidates,
    pushRow,
    projectGit,
    clearExecution: () => { if (!state.busy) state.execution = null },
    execute,
    updateFromBase,
    reconstruct,
    previewRollback,
    rollbackMerge,
    refresh,
    ticket,
    isCurrent,
    toggleFiles,
    toggleSearch,
    toggleMenu,
    toggleLock,
    setSearch,
    setFilter,
    setFolderMode,
    toggleFolder,
    showMore,
    setSelected,
    toggleSelectAll,
    selectPaths,
    clearSelection,
    stagePath,
    unstagePath,
    stageSelected,
    unstageSelected,
    stageAll,
    unstageAll,
    revert,
    remove,
    setMessage,
    commitSnapshot,
    commit,
    suggest,
    dismissNotice,
    toggleApply,
    setMergeTarget,
    setPushAfterMerge,
    toggleInfo,
    setPushChoice,
    mergeSnapshot,
    merge,
    pushSnapshot,
    pushResult,
    fetchRemote,
    refreshWorkBase: readWorkBase,
    dispose,
  }
}

// ── Panel context ────────────────────────────────────────────────────────────────────
// DesignerGitPanel provides this to the worktree area beside the 0033 GIT_PANEL_CONTEXT: the
// session, and the worktree diff intent only the panel can raise.
// the intent opens the panel's Center Diff, the Git modeless `Diff` tab
// detail (0067-R §6); nothing goes up to the Designer Center any more.

export interface GitWorktreeContext {
  worktree: GitWorktreeSession
  /** The one file diff the `Diff` tab shows; null `open` = its list is shown. */
  diff: GitCenterDiffSession
  /** Opens a listed row's diff (compareBase null, §5-2) — the `File management` tab's way in. */
  openFileDiff(path: string, letter: string): void
  /** Opens a `Diff` list row's diff: compareBase = the target its list was read for. */
  openTargetDiff(path: string, letter: string, target: string): void
  /**
   * Opens a confirm dialog bound to `ticket`: the panel closes it when that context goes (Flow /
   * project switch, gate closed, unmount) or `stillValid` turns false (e.g. the merge target
   * changed, ⑤), and runs nothing unless the ticket is still current.
   */
  confirm(request: GitConfirmRequest, ticket: WorktreeTicket, stillValid?: () => boolean): void
}

export const GIT_WORKTREE_CONTEXT: InjectionKey<GitWorktreeContext> = Symbol('designer-git-worktree')

export function useGitWorktree(): GitWorktreeContext {
  const context = inject(GIT_WORKTREE_CONTEXT, null)
  if (!context) throw new Error('Git worktree parts must be used inside DesignerGitPanel.')
  return context
}
