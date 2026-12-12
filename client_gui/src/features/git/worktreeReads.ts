// Reads of the Group worktree session (gitWorktreeSession.ts): E1 status, E8 judgment, E10 results and the `Diff` pane list.
import { pruneSelection } from './worktreeList'
import { fingerprint, type WorktreeCore } from './gitWorktreeModel'
import type { ManualMergeView, WorktreeStatus, WorktreeStatusAfter } from './types'
import { worktreeErrorOf } from './api'
import { nothingToMerge } from './mergeNeed'

export function createWorktreeReads(core: WorktreeCore) {
  const { options, state, marks, wsrc, projectId, groupId, gateOpen } = core
  // ③ Reads asked for while a write runs, sent once afterwards (and coalesced otherwise).
  const pendingReads = { e1: false, e8: false, e10: false, list: false }
  let flushQueued = false

  // ── Reads ──────────────────────────────────────────────────────────────────────────

  // Applies an E1 status of sequence `seq` unless a newer one is already on screen (②).
  function applyStatus(status: WorktreeStatus, seq: number): boolean {
    if (seq < marks.appliedSeq) return false
    marks.appliedSeq = seq
    const before = fingerprint(state.status as WorktreeStatus | null)
    state.status = status
    state.statusLoad = 'ready'
    state.statusError = null
    state.selected = pruneSelection(state.selected, status)
    const after = fingerprint(status)
    if (before !== null && before !== after) dependentsChanged()
    return true
  }

  // §3-2-3: the merge judgment of the chosen target is void until it is read again; an open `Diff`
  // pane reads the same target again (its list stays, "Refreshing"); an open Center Diff of this group
  // reads again. E10 does not depend on the workspace.
  function dependentsChanged(): void {
    const gid = groupId()
    state.merge = null
    if (state.mergeLoad !== 'idle') state.mergeLoad = 'loading'
    requestReads({ e8: true, list: state.infoPane === 'diff' })
    if (gid) options.onCenterDiffRefresh?.({ groupId: gid, closeCompare: false })
  }

  // A worktree write answered: its refreshed status applies, or E1 is read again (status_error).
  function applyAfter(result: WorktreeStatusAfter, seq: number): void {
    if (result.status) applyStatus(result.status, seq)
    else requestReads({ e1: true })
  }

  async function readStatus(): Promise<void> {
    const wt = wsrc()
    const gid = groupId()
    if (!wt || !gid || marks.disposed) return
    const myGen = marks.gen
    const seq = ++marks.e1Seq
    if (!state.status) state.statusLoad = 'loading'
    try {
      const status = await wt.loadStatus(gid)
      if (myGen !== marks.gen || marks.disposed) return
      applyStatus(status, seq)
    } catch (error) {
      if (myGen !== marks.gen || marks.disposed || seq < marks.appliedSeq) return
      const err = worktreeErrorOf(error)
      if (err.network && state.status) {
        // Keep the last answer; the area says it could not read again (§3-2-1).
        state.statusError = 'network'
        return
      }
      if (err.httpStatus === 403 || err.code === 'forbidden') state.forbidden = true
      state.statusError = err.network ? 'network' : err.httpStatus === 403 || err.code === 'forbidden' ? 'forbidden' : 'failed'
      if (state.statusError === 'failed') {
        state.status = null
        state.selected = []
      }
      state.statusLoad = state.status ? 'ready' : 'error'
    }
  }

  async function readMerge(): Promise<void> {
    const wt = wsrc()
    const gid = groupId()
    if (!wt || !gid || marks.disposed) return
    const myGen = marks.gen
    const seq = ++marks.e8Seq
    // null = the default target (work base); its answer then picks the selection.
    const target = state.mergeTarget
    state.mergeLoad = 'loading'
    try {
      const view = await wt.loadManualMerge(gid, target)
      if (myGen !== marks.gen || marks.disposed || seq !== marks.e8Seq || target !== state.mergeTarget) return
      state.mergeTargets = view.targets
      state.mergeSeq = seq
      settleRejectHint(seq, view)
      const eligible = (name: string | null) => view.targets.some((t) => t.name === name && t.eligible)
      if (target === null && !marks.targetChosen) {
        // The first answer picks the default target when it can be chosen. A `Diff` pane opened
        // before it asked for a list there was no target for: it reads that target's list now.
        state.mergeTarget = eligible(view.defaultTarget) ? view.defaultTarget : null
        if (state.mergeTarget && state.infoPane === 'diff') requestReads({ list: true })
      } else if (target === null || !eligible(target)) {
        // No target chosen, or the chosen one is gone / no longer eligible: no judgment, no_target.
        if (target !== null) dropTarget()
        state.merge = null
        state.mergeLoad = 'ready'
        return
      }
      state.merge = view
      state.mergeLoad = 'ready'
    } catch {
      if (myGen !== marks.gen || marks.disposed || seq !== marks.e8Seq || target !== state.mergeTarget) return
      settleRejectHint(seq, null)
      state.merge = null
      state.mergeLoad = 'error'
    }
  }

  // The chosen target left the candidates: the selection empties and the pane list with it.
  function dropTarget(): void {
    state.mergeTarget = null
    state.targetList = null
    state.targetListLoad = 'idle'
  }

  // §3-4(4-1): only a judgment read after the refusal settles the line; a failed read says nothing.
  function settleRejectHint(seq: number, view: ManualMergeView | null): void {
    if (state.rejectHint !== 'pending' || seq <= marks.rejectFrom) return
    if (view?.recovery) state.rejectHint = 'recovery'
    else if (view && !nothingToMerge(view) && (view.aheadOfTarget ?? 0) > 0) state.rejectHint = 'rewound'
    else state.rejectHint = null
  }

  async function readResults(): Promise<void> {
    const wt = wsrc()
    const gid = groupId()
    if (!wt || !gid || marks.disposed) return
    const myGen = marks.gen
    const seq = ++marks.e10Seq
    if (!state.results) state.resultsLoad = 'loading'
    try {
      const results = await wt.loadMergeResults(gid)
      if (myGen !== marks.gen || marks.disposed || seq !== marks.e10Seq) return
      state.results = results
      state.resultsSeq = seq
      state.resultsLoad = 'ready'
      if (state.pushChoice !== null && !results.results.some((r) => r.mergeId === state.pushChoice && r.pushAvailable)) {
        state.pushChoice = null
      }
    } catch {
      if (myGen !== marks.gen || marks.disposed || seq !== marks.e10Seq) return
      state.resultsLoad = 'error'
    }
  }

  // ⑦ The `Diff` pane list of the chosen target; an answer applies only while that target is
  // still chosen and it is the latest request. A new target never shows the old list meanwhile.
  async function readTargetList(): Promise<void> {
    const wt = wsrc()
    const pid = projectId()
    const gid = groupId()
    if (!wt || !pid || !gid || marks.disposed || state.infoPane !== 'diff') return
    const target = state.mergeTarget
    if (!target) {
      state.targetList = null
      state.targetListLoad = 'idle'
      return
    }
    const myGen = marks.gen
    const seq = ++marks.listSeq
    if (state.targetList && state.targetList.target !== target) state.targetList = null
    state.targetListLoad = 'loading'
    try {
      const set = await wt.loadTargetChanges(pid, gid, target)
      if (myGen !== marks.gen || marks.disposed || seq !== marks.listSeq || target !== state.mergeTarget) return
      state.targetList = { target, changes: set.changes }
      state.targetListLoad = 'ready'
    } catch {
      if (myGen !== marks.gen || marks.disposed || seq !== marks.listSeq || target !== state.mergeTarget) return
      state.targetList = null
      state.targetListLoad = 'error'
    }
  }

  function flushReads(): void {
    flushQueued = false
    if (marks.disposed || state.busy) return
    if (!gateOpen.value) {
      pendingReads.e1 = pendingReads.e8 = pendingReads.e10 = pendingReads.list = false
      return
    }
    const reads = { ...pendingReads }
    pendingReads.e1 = pendingReads.e8 = pendingReads.e10 = pendingReads.list = false
    if (reads.e1) void readStatus()
    if (reads.e8) void readMerge()
    if (reads.e10) void readResults()
    if (reads.list) void readTargetList()
  }

  // Reads asked for in one turn go out once; during a write they wait for its answer (③).
  function requestReads(reads: { e1?: boolean; e8?: boolean; e10?: boolean; list?: boolean }): void {
    if (marks.disposed) return
    pendingReads.e1 ||= !!reads.e1
    pendingReads.e8 ||= !!reads.e8
    pendingReads.e10 ||= !!reads.e10
    pendingReads.list ||= !!reads.list
    if (state.busy || flushQueued) return
    flushQueued = true
    void Promise.resolve().then(flushReads)
  }

  return { pendingReads, applyAfter, flushReads, requestReads }
}
