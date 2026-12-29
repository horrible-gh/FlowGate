// Git execution runs of the Group worktree session (gitWorktreeSession.ts): execute, reconstruct and update from base.
import { randomUuid } from '@shared/utils/uuid'
import { worktreeErrorOf } from './api'
import { executeGit, newExecution, type GitExecution, type GitExecutionScope } from './gitExecution'
import {
  SESSION_CARDS,
  type WorktreeCore,
  type WorktreeNoticeArea,
  type WorktreeTicket,
  type WorktreeWrite,
} from './gitWorktreeModel'
import type { MergeRollbackResult, MergeRollbackView, WorktreeNotice, WorktreeSelection } from './types'

export interface WorktreeExecutionDeps {
  ticket(): WorktreeTicket | null
  isCurrent(held: WorktreeTicket): boolean
  reportError(area: WorktreeNoticeArea, error: unknown): void
  setNotice(area: WorktreeNoticeArea, notice: WorktreeNotice): void
  afterRemote(reads: { e1?: boolean; e8?: boolean; e10?: boolean }): void
  write: WorktreeWrite
  noticeCodes: readonly string[]
}

// The stopped run a person closed with ×, one per Flow, kept in this browser: the server keeps answering its latest run, so the
// next read, a Flow switch or a reload would bring it back. Without storage it is kept until the panel goes.
const CLOSED_RUN_KEY = 'flowgate.git.closedRun.'
function storedClosedRun(flowKey: string): string | null {
  try {
    return globalThis.localStorage?.getItem(CLOSED_RUN_KEY + flowKey) ?? null
  } catch {
    return null
  }
}
function storeClosedRun(flowKey: string, jobId: string): void {
  try {
    globalThis.localStorage?.setItem(CLOSED_RUN_KEY + flowKey, jobId)
  } catch {
    // kept in memory only
  }
}

export function createWorktreeExecution(core: WorktreeCore, deps: WorktreeExecutionDeps) {
  const { git, state, marks, src, wsrc } = core
  const { ticket, isCurrent, reportError, setNotice, afterRemote, write, noticeCodes } = deps
  let executionTimer: ReturnType<typeof setTimeout> | null = null
  let executionRead = 0
  const closedRuns = new Map<string, string>()
  const flowKeyOf = (held: WorktreeTicket) => `${held.projectId}:${held.groupId}`

  function isClosed(held: WorktreeTicket, execution: GitExecution | null): boolean {
    if (execution?.status !== 'stopped' || !execution.jobId) return false
    const flowKey = flowKeyOf(held)
    return closedRuns.get(flowKey) === execution.jobId || storedClosedRun(flowKey) === execution.jobId
  }

  /** ×: the run leaves the screen and stays away; another run (another job) is shown as usual. */
  function clearExecution(): void {
    if (state.busy) return
    const held = ticket()
    const run = state.execution
    if (held && run?.status === 'stopped' && run.jobId) {
      closedRuns.set(flowKeyOf(held), run.jobId)
      storeClosedRun(flowKeyOf(held), run.jobId)
    }
    state.execution = null
  }

  function stopExecutionPoll(): void {
    ++executionRead
    if (executionTimer !== null) clearTimeout(executionTimer)
    executionTimer = null
  }

  async function readExecution(): Promise<void> {
    const held = ticket()
    const api = wsrc()
    if (!held || !api?.loadExecution) return
    stopExecutionPoll()
    const seq = executionRead
    try {
      const answer = await api.loadExecution(held.groupId)
      if (!isCurrent(held) || seq !== executionRead) return
      const execution = isClosed(held, answer) ? null : answer
      const wasRunning = state.execution?.status === 'running'
      const before = state.execution
      state.execution = execution
      if (execution?.status === 'running' && !execution.mergeId) state.busy = 'execution'
      else if (state.busy === 'execution') state.busy = null
      if (wasRunning && execution?.status !== 'running') afterRemote({ e1: true, e8: true, e10: true })
      // the run parked on a conflict session. The conflict card comes from git/status, which
      // this poll does not read — it used to appear only after a tab switch. Read it when the wait starts, when
      // the session's AI starts / fails, and on every poll for as long as the card of that session is not shown.
      const waitsOn = execution?.status === 'running' ? execution.mergeId ?? null : null
      if (waitsOn != null && !git.state.busy) {
        const shown = SESSION_CARDS.includes(git.groupCard.value ?? '') && git.pendingRow.value?.mergeId === waitsOn
        const aiChanged = (before?.conflictAi?.state ?? null) !== (execution?.conflictAi?.state ?? null)
        if (!shown || before?.mergeId !== waitsOn || aiChanged) void git.refresh()
      }
    } catch (error) {
      if (!isCurrent(held) || seq !== executionRead) return
      // A disconnected browser cannot declare a server job stopped.
      reportError('apply', error)
    } finally {
      if (isCurrent(held) && seq === executionRead && !state.forbidden) {
        executionTimer = setTimeout(() => { void readExecution() }, 2500)
      }
    }
  }

  // An open `Diff` pane reads its list again with the rest.
  async function execute(scope: GitExecutionScope, selection: WorktreeSelection = { all: true }, resume = false, commitRemaining = false): Promise<void> {
    const held = ticket()
    const api = wsrc()
    // The run commits and updates (project.git.write); a run that goes on to merge / Push also needs project.git.merge.
    if (!held || !api || git.state.readOnly || (scope !== 'commit' && git.state.mergeReadOnly) || state.forbidden || state.busy || git.state.busy) return
    if (SESSION_CARDS.includes(git.groupCard.value ?? '')) return
    if (api.startExecution) {
      if (state.execution?.status === 'running') return
      stopExecutionPoll()
      state.busy = 'execution'
      try {
        const execution = await api.startExecution(held.groupId, {
          scope, target: state.mergeTarget, message: state.message, provider_id: state.providerId,
          ...(state.suggestion?.styled ? { styled: true as const } : {}),
          // crypto.randomUUID() is secure-context-only — undefined on a plain-http origin
          // (http://flowgate.test2), where the run never reached the server ("Request failed. ()").
          ...selection, request_id: randomUuid(),
          ...(resume && state.execution?.jobId ? { resume_from: state.execution.jobId } : {}),
          commit_remaining: commitRemaining,
        })
        if (isCurrent(held)) state.execution = execution
      } catch (error) {
        if (isCurrent(held)) reportError('apply', error)
      } finally {
        if (isCurrent(held)) {
          state.busy = null
          void readExecution()
          afterRemote({ e1: true, e8: true, e10: true })
        }
      }
      return
    }
    const plan = resume && state.execution?.status === 'stopped'
      ? state.execution : newExecution(scope, state.mergeTarget)
    if (resume && commitRemaining && plan.error === 'uncommitted_changes') plan.steps.splice(plan.cursor, 0, 'commit')
    state.execution = plan
    state.busy = 'execution'
    ++marks.e1Seq
    try {
      await executeGit(state.execution, api, { ...held, message: state.message, styled: state.suggestion?.styled,
        providerId: state.providerId, selection, current: () => isCurrent(held) })
    } finally {
      if (isCurrent(held)) {
        state.busy = null
        afterRemote({ e1: true, e8: true, e10: true })
      }
    }
  }

  async function reconstruct(): Promise<void> {
    const held = ticket()
    const api = wsrc()
    const row = git.pendingRow.value
    if (!held || !api?.reconstruct || !row || typeof row.mergeId !== 'number' || row.finalApprovalBound || git.state.conflict?.graphMerge
      || !git.conflictActionable.value || git.state.readOnly || git.state.mergeReadOnly || state.forbidden || state.busy || git.state.busy) return
    state.busy = 'execution'
    ++marks.e1Seq
    let resume = false
    try {
      await src().abortMerge(held.groupId, row.mergeId)
      if (!isCurrent(held)) return
      const result = await api.reconstruct(held.groupId)
      if (!isCurrent(held)) return
      if (state.execution) {
        // Reconstruction changes the work HEAD, so its merge must be checked again.
        // The original commit step remains complete.
        const plan = state.execution
        const update = plan.steps.indexOf('update')
        if (update >= 0) {
          plan.cursor = update
          plan.completed = plan.steps.slice(0, update)
        }
        plan.status = 'stopped'
        plan.error = result.status === 'conflict' ? 'merge_conflict' : null
        resume = result.status === 'updated'
      }
      const noticeCode = result.status === 'conflict' ? 'merge_conflict' : 'updated'
      setNotice('apply', { code: noticeCode })
    } catch (error) {
      if (!isCurrent(held)) return
      const code = worktreeErrorOf(error).code ?? 'request_failed'
      if (state.execution) { state.execution.status = 'stopped'; state.execution.error = code }
      setNotice('apply', { code: noticeCodes.includes(code) ? code : 'failed' })
    } finally {
      if (isCurrent(held)) {
        state.busy = null
        await git.refresh()
        afterRemote({ e1: true, e8: true, e10: true })
      }
    }
    if (resume && isCurrent(held) && state.execution) await execute(state.execution.scope, { all: true }, true)
  }

  async function updateFromBase(): Promise<void> {
    if (git.state.readOnly || state.forbidden || SESSION_CARDS.includes(git.groupCard.value ?? '')) return
    if ((state.status?.counts.changed ?? 1) > 0) return
    return write('apply', 'update', async (api, gid) => {
      if (!api.updateFromBase) throw new Error('update_unavailable')
      return api.updateFromBase(gid)
    }, result => {
      const noticeCode = result.status === 'conflict' ? 'merge_conflict' : result.status === 'no_change' ? 'update_no_change' : 'updated'
      setNotice('apply', { code: noticeCode })
      afterRemote({ e1: true, e8: true, e10: true })
    })
  }

  async function previewRollback(target: string | null): Promise<MergeRollbackView> {
    const held = ticket()
    const api = wsrc()
    if (!held || !api?.loadMergeRollback) throw new Error('rollback_unavailable')
    const view = await api.loadMergeRollback(held.groupId, target)
    if (!isCurrent(held)) throw new Error('context_changed')
    return view
  }

  async function rollbackMerge(target: string | null, expectedLocalTip: string): Promise<MergeRollbackResult> {
    const held = ticket()
    const api = wsrc()
    if (!held || !api?.rollbackMerge || git.state.mergeReadOnly || state.forbidden) throw new Error('rollback_unavailable')
    try {
      return await api.rollbackMerge(held.groupId, target, expectedLocalTip)
    } finally {
      if (isCurrent(held)) afterRemote({ e1: true, e8: true, e10: true })
    }
  }

  return { stopExecutionPoll, readExecution, clearExecution, execute, reconstruct, updateFromBase, previewRollback, rollbackMerge }
}
