// Card actions of the Git session (gitSession.ts): conflict, review, remote apply and Base checkout changes.
import type { DeepReadonly } from 'vue'
import { randomUuid } from '@shared/utils/uuid'
import type { ProjectGitPendingRow } from '@/features/project'
import { gitErrorOf, gitReasonOf } from './api'
import type { GitSource } from './gitSource'
import {
  APPROVE_APPLY_FAILED,
  APPROVE_TERMINAL,
  isResolving,
  lastProvider,
  REJECT_REASON_MAX,
  rememberPriorProvider,
  rememberProvider,
  type ForceCleanupTarget,
  type GitApproveAttempt,
  type GitState,
} from './gitSessionModel'
import type { GitSessionViews } from './gitSessionViews'
import type {
  GitAbortFailureSession,
  GitApplyRequest,
  GitCardKey,
  GitChunkResolution,
  GitForceCleanupPreview,
  GitForceCleanupResult,
  GitNotice,
} from './types'

/** What the actions share with the session that owns them. */
export interface GitSessionCore {
  state: GitState
  src: () => GitSource
  now: () => Date
  views: GitSessionViews
  approval: GitApproveAttempt
  ctx(): number
  disposed(): boolean
  act(card: GitCardKey, key: string, run: () => Promise<void>, after?: { forceConflicts?: boolean }, scope?: 'write' | 'merge'): Promise<void>
  load(opts?: { forceConflicts?: boolean }): Promise<void>
  setNotice(card: GitCardKey, notice: GitNotice): void
  dismissNotice(card: GitCardKey): void
  reportError(card: GitCardKey, error: unknown): void
  activeConflict(): { groupId: string; mergeId: number; row: DeepReadonly<ProjectGitPendingRow> } | null
}

export function createGitSessionActions(core: GitSessionCore) {
  const { state, src, now, approval, act, load, setNotice, dismissNotice, reportError, activeConflict } = core
  const { canMerge, conflictActionable, groupCard, holdView, dirtyView, defaultProviderId } = core.views

  function startAi(card: GitCardKey = 'conflict', providerId: string | null = null): Promise<void> {
    const target = activeConflict()
    if (!target || isResolving(state.ai) || !conflictActionable.value) return Promise.resolve()
    return act(card, 'ai', async () => {
      try {
        const runId = await src().startConflictAi(target.groupId, target.mergeId, providerId)
        if (providerId) {
          const before = state.aiProviderId ?? lastProvider(state.projectId)
          if (before && before !== providerId) rememberPriorProvider(state.projectId, target.mergeId, before)
        }
        state.aiProviderId = providerId
        state.aiOutcome = null
        if (providerId) rememberProvider(state.projectId, providerId)
        // Optimistic only until the first active read right after (§4.4 job/session).
        state.ai = { active: true, runId, status: 'running', actionScope: 'resolve_conflict' }
      } catch (error) {
        const err = gitErrorOf(error)
        if (!err.network && err.status === 409) {
          setNotice(card, { code: 'ai_running' })
          return
        }
        throw error
      }
    }, {}, 'merge')
  }

  function abortMerge(): Promise<void> {
    const target = activeConflict()
    if (!target) return Promise.resolve()
    // The review card's "취소" needs no conflicts answer; the conflict card's does (§3.7).
    if (groupCard.value !== 'review' && !conflictActionable.value) return Promise.resolve()
    const card: GitCardKey = groupCard.value === 'review' ? 'review' : 'conflict'
    // The conflicts answer is read again either way: a refused abort leaves "Cleanup failed" (`abort_failure`) on the session.
    return act(card, 'abort', () => src().abortMerge(target.groupId, target.mergeId), { forceConflicts: true }, 'merge')
  }

  async function abortOpenSession(target: ForceCleanupTarget): Promise<{ code: string; reason: string | null } | null> {
    // Not a notice code: the Git tab words it (GitQuickActions REASONS.git_busy).
    const busyCode = 'git_busy'
    if (!canMerge.value || core.disposed()) return { code: busyCode, reason: null }
    const myCtx = core.ctx()
    let refused: { code: string; reason: string | null } | null = null
    state.busy = 'abort'
    try {
      await src().abortMerge(target.groupId, target.mergeId)
    } catch (error) {
      const err = gitErrorOf(error)
      if (err.status === 403 || err.code === 'forbidden') state.forbidden = true
      refused = { code: err.network ? 'network' : err.code ?? String(err.status ?? 'failed'), reason: gitReasonOf(err) }
    } finally {
      state.busy = null
    }
    if (myCtx === core.ctx() && !core.disposed()) await load({ forceConflicts: true })
    return refused
  }

  async function forceCleanupPreview(target?: ForceCleanupTarget): Promise<GitForceCleanupPreview | null> {
    const wanted = target ?? activeConflict()
    const read = src().fetchForceCleanupPreview
    if (!wanted || !read) return null
    try {
      return await read(wanted.groupId, wanted.mergeId)
    } catch (error) {
      reportError('conflict', error)
      return null
    }
  }

  async function forceCleanup(target?: ForceCleanupTarget): Promise<GitForceCleanupResult | null> {
    const wanted = target ?? activeConflict()
    const run = src().forceCleanup
    if (!wanted || !run) return null
    let result: GitForceCleanupResult | null = null
    await act('conflict', 'force_cleanup', async () => {
      result = await run(wanted.groupId, wanted.mergeId)
    }, { forceConflicts: true }, 'merge')
    return result
  }

  async function loadAbortFailures(): Promise<GitAbortFailureSession[]> {
    const pid = state.projectId
    const read = src().fetchAbortFailures
    if (!pid || !read) return []
    try {
      return await read(pid)
    } catch {
      // 403 (not an administrator) or a failed read: nothing to list.
      return []
    }
  }

  // direct resolve: one file's chunks, then the conflicts / status read
  // again so the file's state (and, once nothing is left, the review card) follows the server.
  async function resolveFile(path: string, chunks: GitChunkResolution[]): Promise<boolean> {
    const target = activeConflict()
    const resolve = src().resolveConflictFile
    if (!target || !resolve || !conflictActionable.value || isResolving(state.ai) || !chunks.length) return false
    let ok = false
    await act('window', 'resolve', async () => {
      await resolve(target.groupId, target.mergeId, path, chunks)
      ok = true
    }, { forceConflicts: true }, 'merge')
    return ok
  }

  // §B (0001-B decisions): step 1 of "새 커밋으로 다시 승인" — close the conflict review with the
  // existing abort. The decision cancel and the new approval stay with the gate (and the person).
  async function abortForReapproval(): Promise<boolean> {
    const target = activeConflict()
    if (!target || !canMerge.value || core.disposed()) return false
    if (groupCard.value !== 'review' && !conflictActionable.value) return false
    const card: GitCardKey = groupCard.value === 'review' ? 'review' : 'conflict'
    let ok = false
    await act(card, 'reapprove', async () => {
      await src().abortMerge(target.groupId, target.mergeId)
      ok = true
    }, { forceConflicts: true }, 'merge')
    return ok
  }

  function cancelAi(): Promise<void> {
    const runId = state.ai?.runId
    if (!runId) return load()
    return act('conflict', 'cancel', async () => {
      try {
        await src().cancelAiRun(runId)
      } catch (error) {
        const err = gitErrorOf(error)
        // No such run / already over: the re-read shows where things stand.
        if (!err.network && (err.status === 404 || err.status === 409)) return
        throw error
      }
    }, { forceConflicts: true }, 'merge')
  }

  function approve(): Promise<void> {
    const target = activeConflict()
    const review = state.review
    if (!target || !review?.fingerprint || !review.canApprove || review.mergeId !== target.mergeId) return Promise.resolve()
    const fingerprint = review.fingerprint
    if (!approval.attempt || approval.attempt.mergeId !== target.mergeId || approval.attempt.fingerprint !== fingerprint) {
      approval.attempt = { mergeId: target.mergeId, fingerprint, id: randomUuid() }
    }
    const attemptId = approval.attempt.id
    return act('review', 'approve', async () => {
      let result
      try {
        result = await src().approveReview(target.groupId, target.mergeId, attemptId, fingerprint)
      } catch (error) {
        const err = gitErrorOf(error)
        // A resend after a network failure must carry the same attempt id.
        if (err.network) throw error
        approval.attempt = null
        if (err.code === 'review_not_ready' || err.code === 'invalid_state') return
        if (err.code === 'invalid_attempt_id') {
          setNotice('review', { code: 'failed', params: { code: err.code } })
          return
        }
        throw error
      }
      // Any answer that is not final gets a new attempt id next time.
      approval.attempt = null
      if (APPROVE_TERMINAL.includes(result.status)) return
      if (APPROVE_APPLY_FAILED.includes(result.status)) {
        setNotice('review', { code: 'apply_failed', params: { n: result.errorCount } })
      }
      // re_review / reconciling: the review re-read carries the new state, its reason line
      // and (re_review) the new fingerprint. A re_review after a rejected push is NOT a
      // remote-apply failure record (§3.6).
    }, {}, 'merge')
  }

  function openReject(open: boolean): void {
    state.rejectOpen = open
    if (!open) state.rejectReason = ''
    dismissNotice('review')
  }

  function setRejectReason(reason: string): void {
    state.rejectReason = reason
  }

  function reject(): Promise<void> {
    const target = activeConflict()
    const review = state.review
    const providerId = defaultProviderId.value
    if (!target || !review?.canReject || !providerId) return Promise.resolve()
    const reason = state.rejectReason.trim()
    if (!reason || reason.length > REJECT_REASON_MAX) {
      setNotice('review', { code: 'invalid_reason' })
      return Promise.resolve()
    }
    return act('review', 'reject', async () => {
      const result = await src().rejectReview(target.groupId, target.mergeId, reason, providerId)
      state.rejectOpen = false
      state.rejectReason = ''
      // The server restored the conflict and started a new resolver run on the group.
      if (result.resolverRunId) {
        state.ai = { active: true, runId: result.resolverRunId, status: 'running', actionScope: 'resolve_conflict' }
      }
    }, { forceConflicts: true }, 'merge')
  }

  function targetOf(request: GitApplyRequest): string {
    if (request.kind === 'finalize') return request.targetBranch ?? state.status?.baseBranch ?? request.groupId
    return request.branch ?? state.status?.baseBranch ?? ''
  }

  // Runs a remote-apply request; a push_rejected answer becomes (or refreshes) the failure
  // record holding the very request, so `Apply again` resends it unchanged (§3.6, §4.4).
  async function runApply(request: GitApplyRequest): Promise<void> {
    try {
      if (request.kind === 'finalize') await src().finalize(request.groupId, request.action, request.targetBranch)
      else await src().push(request.projectId, request.branch)
      if (state.pushFailure && state.pushFailure.request === request) state.pushFailure = null
    } catch (error) {
      const err = gitErrorOf(error)
      if (!err.network && err.code === 'push_rejected') {
        state.pushFailure = {
          request,
          code: err.code,
          httpStatus: err.status,
          at: now().toISOString(),
          target: targetOf(request),
        }
        return
      }
      throw error
    }
  }

  function applyNow(): Promise<void> {
    const hold = holdView.value
    if (!hold || hold.blockReason || !hold.action) return Promise.resolve()
    const request: GitApplyRequest = {
      kind: 'finalize',
      groupId: hold.groupId,
      action: hold.action,
      targetBranch: hold.requestTargetBranch,
    }
    return act('hold', 'apply', () => runApply(request), {}, 'merge')
  }

  function retryApply(): Promise<void> {
    const failure = state.pushFailure
    if (!failure) return Promise.resolve()
    // The stored request object itself, never a request rebuilt from today's state.
    const request = failure.request as GitApplyRequest
    return act('push', 'retry', () => runApply(request), {}, 'merge')
  }

  function setCommitMessage(message: string): void {
    state.commitMessage = message
  }

  // A 409 from an S2 "all new files" request that is not one of the ordinary refusals means
  // the new-file total changed since it was shown: nothing was changed, show it again (§3.5).
  function s2Refusal(error: unknown): boolean {
    const err = gitErrorOf(error)
    return !err.network && err.status === 409 && err.code !== 'git_busy' && err.code !== 'invalid_state'
  }

  function commit(): Promise<void> {
    const pid = state.projectId
    const dirty = dirtyView.value
    if (!pid || !dirty || dirty.blockReason) return Promise.resolve()
    const message = state.commitMessage
    return act('dirty', 'commit', async () => {
      let result
      if (dirty.truncated) {
        const commitAll = src().baseCommitAll
        if (dirty.stage !== 2 || !commitAll || dirty.untrackedTotal === null) return
        try {
          result = await commitAll(pid, message, dirty.untrackedTotal)
        } catch (error) {
          if (s2Refusal(error)) return setNotice('dirty', { code: 'untracked_changed' })
          throw error
        }
      } else {
        // The received lists are the whole set here: tracked has no cap, untracked is not cut.
        result = await src().baseCommit(pid, message, [...dirty.tracked, ...dirty.untracked])
      }
      if (result.committed) state.commitMessage = ''
    })
  }

  function revertAll(): Promise<void> {
    const pid = state.projectId
    const dirty = dirtyView.value
    if (!pid || !dirty || dirty.blockReason) return Promise.resolve()
    return act('dirty', 'revert', async () => {
      let failed = 0
      if (dirty.truncated) {
        // S2: one request for tracked + every new file, so a total mismatch leaves the tracked
        // files unreverted too — nothing changes until the shown total is confirmed (§4.6).
        const revertAll = src().baseRevertAll
        if (dirty.stage !== 2 || !revertAll || dirty.untrackedTotal === null) return
        try {
          const reverted = await revertAll(pid, dirty.tracked, dirty.untrackedTotal)
          failed += reverted.results.filter((r) => r.result === 'error').length
        } catch (error) {
          if (s2Refusal(error)) return setNotice('dirty', { code: 'untracked_changed' })
          throw error
        }
        if (failed) setNotice('dirty', { code: 'partial_failed', params: { n: failed } })
        return
      }
      // tracked first; a failed request stops before anything is deleted.
      if (dirty.tracked.length) {
        const reverted = await src().baseRevert(pid, dirty.tracked)
        failed += reverted.results.filter((r) => r.result === 'error').length
      }
      if (dirty.untracked.length) {
        const removed = await src().baseRemove(pid, dirty.untracked)
        failed += removed.results.filter((r) => r.result === 'error').length
      }
      if (failed) setNotice('dirty', { code: 'partial_failed', params: { n: failed } })
    })
  }

  // ── Windows (§6.4) ─────────────────────────────────────────────────────────────────

  return {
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
  }
}
