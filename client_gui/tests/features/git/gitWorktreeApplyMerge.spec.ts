import { afterEach, describe, expect, it } from 'vitest'
import type { ManualMergeView } from '@/features/git/types'
import { gitError, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, noDetails, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import {
  alwaysAnswer,
  argsOf,
  countOf,
  disposeSessions,
  failOnce,
  G,
  openFlow,
  readCounts,
  setupSession,
  type Session,
} from '@testkit/seed/features/git/worktreeSessionFixture'
import { deferred, type Deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The merge button of the Git apply area: the target choice, the merge request and what each merge answer leaves.

const calls = (t: Session) => ({ git: countOf(t.fake, 'loadStatus'), ...readCounts(t) })

const open = (t: Session) => openFlow(t)

const snapshotOf = (t: Session) => {
  const snapshot = t.session.mergeSnapshot()
  if (!snapshot) throw new Error('merge not allowed')
  return snapshot
}

// The merge judgments of a target choice answer late: each call waits for its own answer.
function holdE8(t: Session) {
  const held: Array<{ target: string | null; answer: Deferred<ManualMergeView> }> = []
  alwaysAnswer(t.wt, 'loadManualMerge', (...args: unknown[]) => {
    const answer = deferred<ManualMergeView>()
    held.push({ target: args[1] as string | null, answer })
    return answer.promise
  })
  return held
}

afterEach(() => {
  disposeSessions()
})

describe('gitWorktreeApply — merge target', () => {
  it('the first merge judgment picks the default target; only its targets can be chosen; an ineligible one cannot', async () => {
    const t = setupSession({
      wt: {
        merge: manualMergeView({
          targets: [
            { name: 'v0.2', kind: 'base', eligible: true, blockedReason: null, isWorkBase: true },
            { name: 'release', kind: 'local', eligible: true, blockedReason: null, isWorkBase: false },
            { name: 'remote-x', kind: 'local', eligible: false, blockedReason: 'remote_only', isWorkBase: false },
          ],
        }),
      },
    })
    await open(t)
    expect(t.session.state.mergeTarget).toBe('v0.2')
    expect(t.session.state.mergeTargets.map((x) => x.name)).toEqual(['v0.2', 'release', 'remote-x'])
    expect(t.session.reasons.value.merge).toEqual({ disabled: false, code: null })
    expect(t.session.applySummary.value).toEqual({ kind: 'ahead', n: 1 })
    const before = calls(t)
    t.session.setMergeTarget('remote-x')
    t.session.setMergeTarget('unknown')
    await settle()
    expect(t.session.state.mergeTarget).toBe('v0.2')
    expect(calls(t)).toEqual(before)
  })

  it('a target switch clears the old judgment at once, a late old answer is dropped, and the new one applies', async () => {
    const t = setupSession()
    await open(t)
    const held = holdE8(t)
    t.session.refresh()
    await settle()
    expect(held.map((h) => h.target)).toEqual(['v0.2'])
    // The target is switched while the re-read of the old one is still out.
    t.session.setMergeTarget('release')
    await settle()
    expect(held.map((h) => h.target)).toEqual(['v0.2', 'release'])
    expect(t.session.state.merge).toBeNull()
    expect(t.session.state.mergeLoad).toBe('loading')
    expect(t.session.reasons.value.merge).toEqual({ disabled: true, code: null })
    expect(t.session.applySummary.value).toEqual({ kind: 'checking' })
    expect(t.session.mergeSnapshot()).toBeNull()
    // The old target answers late with a mergeable judgment: dropped.
    held[0].answer.resolve(manualMergeView({ aheadOfTarget: 9 }))
    await settle()
    expect(t.session.state.merge).toBeNull()
    expect(t.session.state.mergeTarget).toBe('release')
    expect(t.session.reasons.value.merge.disabled).toBe(true)
    // The new target answers: its own numbers and reason.
    held[1].answer.resolve(
      manualMergeView({
        canMerge: false,
        aheadOfTarget: 3,
        blocked: [{ code: 'merge_conflict_open', reason: null, details: noDetails() }],
      }),
    )
    await settle()
    expect(t.session.state.merge?.aheadOfTarget).toBe(3)
    expect(t.session.reasons.value.merge).toEqual({ disabled: true, code: 'merge_conflict_open' })
    expect(t.session.applySummary.value).toEqual({ kind: 'ahead', n: 3 })
  })

  it('a chosen target that is no longer eligible empties the selection: no_target, no judgment', async () => {
    const t = setupSession()
    await open(t)
    t.wt.db.merge = manualMergeView({
      targets: [
        { name: 'v0.2', kind: 'base', eligible: true, blockedReason: null, isWorkBase: true },
        { name: 'release', kind: 'local', eligible: false, blockedReason: 'workspace_busy', isWorkBase: false },
      ],
    })
    t.session.setMergeTarget('release')
    await settle()
    expect(t.session.state.mergeTarget).toBeNull()
    expect(t.session.state.merge).toBeNull()
    expect(t.session.reasons.value.merge).toEqual({ disabled: true, code: 'no_target' })
    // A refresh keeps it empty (no default picked over the person's choice) and still settles.
    t.session.refresh()
    await settle()
    expect(t.session.state.mergeTarget).toBeNull()
    expect(t.session.state.mergeLoad).toBe('ready')
  })

  it('no eligible default target: nothing is chosen and the merge says no_target', async () => {
    const t = setupSession({
      wt: {
        merge: manualMergeView({
          targets: [{ name: 'v0.2', kind: 'base', eligible: false, blockedReason: 'owner_mismatch', isWorkBase: true }],
        }),
      },
    })
    await open(t)
    expect(t.session.state.mergeTarget).toBeNull()
    expect(t.session.reasons.value.merge.code).toBe('no_target')
  })

  it('a merge dialog opened before another judgment or target is on screen sends nothing', async () => {
    const t = setupSession()
    await open(t)
    const snapshot = snapshotOf(t)
    expect(snapshot).toMatchObject({ target: 'v0.2', ahead: 1, recovery: false, push: false })
    // A re-read lands a newer judgment for the same target.
    t.session.refresh()
    await settle()
    await t.session.merge(snapshot)
    expect(countOf(t.wt, 'manualMerge')).toBe(0)
    expect(t.session.state.notices.apply?.code).toBe('judgment_changed')
    // The target changed after the dialog opened.
    const again = snapshotOf(t)
    t.session.setMergeTarget('release')
    await settle()
    await t.session.merge(again)
    expect(countOf(t.wt, 'manualMerge')).toBe(0)
  })
})

describe('gitWorktreeApply — the merge request and approval', () => {
  it('unchecked sends push=false; checked sends push=true; the target is the fixed one', async () => {
    const t = setupSession()
    await open(t)
    await t.session.merge(snapshotOf(t))
    expect(argsOf(t.wt, 'manualMerge').at(-1)).toEqual([G, 'v0.2', false])
    t.session.setPushAfterMerge(true)
    t.session.setMergeTarget('release')
    await settle()
    const snapshot = snapshotOf(t)
    expect(snapshot).toMatchObject({ target: 'release', push: true, ahead: 1 })
    await t.session.merge(snapshot)
    expect(argsOf(t.wt, 'manualMerge').at(-1)).toEqual([G, 'release', true])
    // Never the Base checkout push or finalize.
    expect(countOf(t.fake, 'push')).toBe(0)
    expect(countOf(t.fake, 'finalize')).toBe(0)
  })

  it('a pending review, a final-approval binding or an open gate never disables a merge', async () => {
    const t = setupSession({
      wt: {
        merge: manualMergeView({
          approval: { acDocId: 'p.m.0001.0009-AC', status: 'pending_review', finalApprovalBound: true },
          graph: { runPresent: true, blocker: null, gateOpen: true },
          admissionBasis: 'no_wf_done',
        }),
        status: worktreeStatus({ gitState: { status: 'waiting', rootWfDone: false, finalApprovalBound: true } }),
      },
      gitStatus: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null })] }),
    })
    await open(t)
    expect(t.session.reasons.value.merge).toEqual({ disabled: false, code: null })
    await t.session.merge(snapshotOf(t))
    expect(countOf(t.wt, 'manualMerge')).toBe(1)
  })
})

describe('gitWorktreeApply — merge results', () => {
  it('a merged result shows its notice and reads the status, the judgment and the results again; the area stays', async () => {
    const t = setupSession()
    await open(t)
    const before = calls(t)
    t.session.setPushAfterMerge(true)
    await t.session.merge(snapshotOf(t))
    await settle()
    expect(t.session.state.notices.apply).toEqual({ code: 'merged_pushed', params: { target: 'v0.2' } })
    expect(calls(t)).toEqual({ ...before, git: before.git + 1, status: before.status + 1, merge: before.merge + 1, results: before.results + 1 })
    expect(t.session.state.status).not.toBeNull()
    expect(t.session.state.busy).toBeNull()
  })

  it('a recovered merge says so; a conflict is handed over through a status read', async () => {
    const t = setupSession()
    await open(t)
    const merged = {
      status: 'merged',
      groupStatus: 'none',
      worktreeKept: true,
      action: 'merge_only',
      targetBranch: 'v0.2',
      mergeCommit: 'aaaaaaa',
      mergeCommitSha: 'a'.repeat(40),
      pushed: false,
      recovered: true,
      mergeId: 11,
      conflictFileCount: 0,
      excludedArtifactCount: 0,
      jobId: 'job-1',
    }
    t.wt.once('manualMerge', async () => merged)
    await t.session.merge(snapshotOf(t))
    await settle()
    expect(t.session.state.notices.apply).toEqual({ code: 'recovered', params: { target: 'v0.2' } })

    const before = calls(t)
    t.fake.db.status = gitStatus({ pending: [pendingRow({ status: 'conflict', mergeId: 7 })] })
    t.wt.once('manualMerge', async () => ({
      ...merged,
      status: 'conflict',
      groupStatus: 'conflict',
      mergeCommit: null,
      mergeCommitSha: null,
      recovered: false,
      mergeId: 7,
      conflictFileCount: 2,
    }))
    await t.session.merge(snapshotOf(t))
    await settle()
    expect(t.session.state.notices.apply?.code).toBe('merge_conflict')
    expect(calls(t).git).toBe(before.git + 1)
    expect(t.git.groupCard.value).toBe('conflict')
  })

  it('nothing_to_merge gives one notice per reason; already_recorded points at its result row', async () => {
    const t = setupSession({ wt: { results: mergeResults({ results: [mergeResultRow({ mergeId: 11 })] }) } })
    await open(t)
    const refusal = (reason: string | null, mergeId: number | null = null) =>
      Object.assign(gitError(409, 'nothing_to_merge'), {
        response: { status: 409, data: { ok: false, error: { code: 'nothing_to_merge', message: 'x', details: { reason, merge_id: mergeId } } } },
      })
    for (const [reason, code] of [
      [null, 'nothing_to_merge'],
      ['target_synced_contains', 'target_synced_contains'],
    ] as const) {
      failOnce(t.wt, 'manualMerge', refusal(reason))
      await t.session.merge(snapshotOf(t))
      await settle()
      expect(t.session.state.notices.apply?.code).toBe(code)
    }
    const before = calls(t)
    failOnce(t.wt, 'manualMerge', refusal('already_recorded', 11))
    await t.session.merge(snapshotOf(t))
    await settle()
    expect(t.session.state.notices.apply?.code).toBe('already_recorded')
    expect(t.session.state.highlightMergeId).toBe(11)
    expect(t.session.pushRow.value?.mergeId).toBe(11)
    expect(calls(t)).toMatchObject({ merge: before.merge + 1, results: before.results + 1 })
    expect(countOf(t.wt, 'manualMerge')).toBe(3)
  })

  it('uncommitted changes (with protected ones), a queued job and a target refusal: notices and reads, no resend', async () => {
    const t = setupSession()
    await open(t)
    const withDetails = (httpStatus: number, code: string, details: Record<string, unknown>) =>
      Object.assign(gitError(httpStatus, code), {
        response: { status: httpStatus, data: { ok: false, error: { code, message: 'x', details } } },
      })
    let before = calls(t)
    failOnce(t.wt, 'manualMerge', withDetails(409, 'uncommitted_changes', { count: 4, protected_uncommitted: 2 }))
    await t.session.merge(snapshotOf(t))
    await settle()
    expect(t.session.state.notices.apply).toEqual({ code: 'uncommitted_protected', tone: 'error', params: { n: 4, protected: 2 } })
    expect(calls(t)).toMatchObject({ status: before.status + 1, merge: before.merge + 1 })

    before = calls(t)
    failOnce(t.wt, 'manualMerge', withDetails(409, 'git_busy', { job_id: 'job-7' }))
    await t.session.merge(snapshotOf(t))
    await settle()
    expect(t.session.state.notices.apply?.code).toBe('queued')

    failOnce(t.wt, 'manualMerge', withDetails(409, 'merge_target_busy', {}))
    await t.session.merge(snapshotOf(t))
    await settle()
    expect(t.session.state.notices.apply).toEqual({ code: 'merge_target_unavailable', tone: 'error', params: { code: 'merge_target_busy' } })
    failOnce(t.wt, 'manualMerge', gitError(409, 'graph_execution_active'))
    await t.session.merge(snapshotOf(t))
    await settle()
    expect(t.session.state.notices.apply?.code).toBe('graph_execution_active')
    expect(countOf(t.wt, 'manualMerge')).toBe(4)
  })

  it('push_rejected of a new merge makes no rewound claim until the re-read judgment says so', async () => {
    const t = setupSession()
    await open(t)
    t.session.setPushAfterMerge(true)
    const before = calls(t)
    failOnce(t.wt, 'manualMerge', gitError(500, 'push_rejected'))
    const held = holdE8(t)
    await t.session.merge(snapshotOf(t))
    await settle()
    expect(t.session.state.notices.apply).toEqual({ code: 'merge_push_rejected', tone: 'error' })
    // Until the re-read judgment is in, only the first line.
    expect(t.session.state.rejectHint).toBe('pending')
    expect(calls(t)).toMatchObject({ git: before.git + 1, status: before.status + 1, merge: before.merge + 1, results: before.results + 1 })
    expect(held.map((h) => h.target)).toEqual(['v0.2'])
    held[0].answer.resolve(manualMergeView({ aheadOfTarget: 1, recovery: false }))
    await settle()
    expect(t.session.state.rejectHint).toBe('rewound')
    expect(countOf(t.wt, 'manualMerge')).toBe(1)
  })

  it('push_rejected while recovering an unpushed merge: the re-read says recovery; pressing again sends the merge once more', async () => {
    const t = setupSession({
      wt: {
        merge: manualMergeView({ aheadOfTarget: 0, recovery: true, mergeNeeded: true }),
        results: mergeResults({ groupStatus: 'none' }),
      },
    })
    await open(t)
    t.session.setPushAfterMerge(true)
    const first = snapshotOf(t)
    expect(first).toMatchObject({ ahead: 0, recovery: true, push: true })
    failOnce(t.wt, 'manualMerge', gitError(500, 'push_rejected'))
    t.wt.db.merge = manualMergeView({ aheadOfTarget: 0, recovery: true, mergeNeeded: true })
    t.wt.db.results = mergeResults({ groupStatus: 'waiting' })
    t.wt.db.status = worktreeStatus({ gitState: { status: 'waiting', rootWfDone: false, finalApprovalBound: false } })
    await t.session.merge(first)
    await settle()
    expect(t.session.state.rejectHint).toBe('recovery')
    expect(t.session.state.results?.groupStatus).toBe('waiting')
    // Nothing is sent again by itself; the merge is offered again as a recovery.
    expect(countOf(t.wt, 'manualMerge')).toBe(1)
    expect(t.session.reasons.value.merge).toEqual({ disabled: false, code: null })
    const again = snapshotOf(t)
    expect(again).toMatchObject({ target: 'v0.2', recovery: true, push: true })
    await t.session.merge(again)
    expect(countOf(t.wt, 'manualMerge')).toBe(2)
    expect(argsOf(t.wt, 'manualMerge').at(-1)).toEqual([G, 'v0.2', true])
    // A manual merge never records a push failure window.
    expect(t.git.state.windows).toEqual([])
  })

  it('a failed re-read after push_rejected leaves no hint line', async () => {
    const t = setupSession()
    await open(t)
    failOnce(t.wt, 'manualMerge', gitError(500, 'push_rejected'))
    failOnce(t.wt, 'loadManualMerge', gitError(500, 'git_error'))
    await t.session.merge(snapshotOf(t))
    await settle()
    expect(t.session.state.rejectHint).toBeNull()
    expect(t.session.state.mergeLoad).toBe('error')
    expect(t.session.reasons.value.merge.code).toBe('merge_unread')
  })
})
