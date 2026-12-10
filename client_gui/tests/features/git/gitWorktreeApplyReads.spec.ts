import { afterEach, describe, expect, it } from 'vitest'
import type { FlowChangeSet } from '@/features/project'
import { gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { manualMergeView, mergeResults, mergeResultRow, noDetails, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import {
  alwaysAnswer,
  argsOf,
  countOf,
  disposeSessions,
  G,
  openFlow,
  P,
  readCounts,
  setupSession,
  type Session,
} from '@testkit/seed/features/git/worktreeSessionFixture'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The Diff pane list and the comparison Center Diff of the apply area, what a changed status re-reads, and the summary word.

const calls = (t: Session) => ({ git: countOf(t.fake, 'loadStatus'), ...readCounts(t) })

const open = (t: Session) => openFlow(t)

const changes = (target: string, paths: string[]): FlowChangeSet => ({
  groupId: G,
  branch: 'flowgate_v02_0008',
  commit: 'h1',
  baseBranch: target,
  changes: paths.map((path) => ({ path, status: 'M' })),
})

afterEach(() => {
  disposeSessions()
})

describe('gitWorktreeApply — Diff pane list and target comparison Center Diff', () => {
  it('opening the Diff pane reads the list of the chosen target once; folding the area closes the pane', async () => {
    const t = setupSession({ wt: { targetChanges: { 'v0.2': changes('v0.2', ['a.ts', 'b.ts']) } } })
    await open(t)
    expect(calls(t).list).toBe(0)
    t.session.toggleApply()
    t.session.toggleInfo('diff')
    await settle()
    expect(argsOf(t.wt, 'loadTargetChanges')).toContainEqual([P, G, 'v0.2'])
    expect(t.session.state.targetList).toEqual({ target: 'v0.2', changes: changes('v0.2', ['a.ts', 'b.ts']).changes })
    t.session.toggleInfo('status')
    expect(t.session.state.infoPane).toBe('status')
    t.session.toggleApply()
    expect(t.session.state.infoPane).toBeNull()
  })

  it('a target switch with the pane open: the old list goes at once, the new target is read once, a late old list is dropped', async () => {
    const t = setupSession()
    await open(t)
    const lists: Array<{ target: string; answer: ReturnType<typeof deferred<FlowChangeSet>> }> = []
    alwaysAnswer(t.wt, 'loadTargetChanges', (...args: unknown[]) => {
      const answer = deferred<FlowChangeSet>()
      lists.push({ target: args[2] as string, answer })
      return answer.promise
    })
    t.session.toggleApply()
    t.session.toggleInfo('diff')
    await settle()
    lists[0].answer.resolve(changes('v0.2', ['a.ts']))
    await settle()
    expect(t.session.state.targetList?.target).toBe('v0.2')
    // The list of the current target is read again (refresh), then the other target is chosen before that answer.
    t.session.refresh()
    await settle()
    t.session.setMergeTarget('release')
    expect(t.session.state.targetList).toBeNull()
    expect(t.session.state.targetListLoad).toBe('loading')
    await settle()
    expect(lists.map((l) => l.target)).toEqual(['v0.2', 'v0.2', 'release'])
    lists[1].answer.resolve(changes('v0.2', ['late.ts']))
    await settle()
    expect(t.session.state.targetList).toBeNull()
    lists[2].answer.resolve(changes('release', ['r.ts']))
    await settle()
    expect(t.session.state.targetList).toEqual({ target: 'release', changes: [{ path: 'r.ts', status: 'M' }] })
  })

  it('a target change closes a comparison Center Diff of this group; a status change only re-reads', async () => {
    const t = setupSession()
    await open(t)
    t.session.setMergeTarget('release')
    expect(t.refreshes).toEqual([{ groupId: G, closeCompare: true }])
    await settle()
    await t.session.stagePath('src/a.ts')
    await settle()
    expect(t.refreshes.at(-1)).toEqual({ groupId: G, closeCompare: false })
  })

  it('a new status fingerprint re-reads the open list for the same target, which stays while it reads', async () => {
    const t = setupSession({ wt: { targetChanges: { 'v0.2': changes('v0.2', ['src/a.ts']) } } })
    await open(t)
    t.session.toggleApply()
    t.session.toggleInfo('diff')
    await settle()
    const before = calls(t)
    const reread = deferred<FlowChangeSet>()
    t.wt.once('loadTargetChanges', () => reread.promise)
    await t.session.revert('src/a.ts')
    await settle()
    expect(calls(t).list).toBe(before.list + 1)
    expect(argsOf(t.wt, 'loadTargetChanges').at(-1)).toEqual([P, G, 'v0.2'])
    expect(t.session.state.targetList?.target).toBe('v0.2')
    expect(t.session.state.targetListLoad).toBe('loading')
    reread.resolve(changes('v0.2', []))
    await settle()
    expect(t.session.state.targetList?.changes).toEqual([])
  })

  it('a Flow switch drops a late list answer and resets the area: folded, unchecked, no pane', async () => {
    const t = setupSession()
    await open(t)
    const late = deferred<FlowChangeSet>()
    t.wt.once('loadTargetChanges', () => late.promise)
    t.session.toggleApply()
    t.session.setPushAfterMerge(true)
    t.session.toggleInfo('diff')
    await settle()
    await openFlow(t, { groupId: 'p.m.0002', name: 'B' })
    late.resolve(changes('v0.2', ['a.ts']))
    await settle()
    expect(t.session.state.targetList).toBeNull()
    expect(t.session.state).toMatchObject({ applyOpen: false, pushAfterMerge: false, infoPane: null })
  })
})

describe('gitWorktreeApply — reads after a changed status and the merge button after a revert', () => {
  it('a changed pending row reads the status, the judgment and the results once; a poll with the same state reads nothing', async () => {
    const t = setupSession()
    await open(t)
    const before = calls(t)
    t.fake.db.status = gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null })] })
    await t.git.refresh()
    await settle()
    expect(calls(t)).toEqual({ ...before, git: before.git + 1, status: before.status + 1, merge: before.merge + 1, results: before.results + 1 })
    const again = calls(t)
    await t.git.refresh()
    await settle()
    expect(calls(t)).toEqual({ ...again, git: again.git + 1 })
  })

  it('reverting the last uncommitted file turns the merge button on without a refresh', async () => {
    const t = setupSession({
      wt: {
        merge: manualMergeView({
          canMerge: false,
          aheadOfTarget: 2,
          blocked: [{ code: 'uncommitted_changes', reason: null, details: noDetails({ count: 1 }) }],
          uncommitted: { blocking: 1, counts: { unstaged: 1 }, protectedUncommitted: 0, reason: null },
        }),
      },
    })
    await open(t)
    expect(t.session.reasons.value.merge).toEqual({ disabled: true, code: 'uncommitted_changes', params: { n: 1, protected: 0 } })
    t.wt.db.merge = manualMergeView({ aheadOfTarget: 2 })
    await t.session.revert('src/a.ts')
    await settle()
    expect(t.session.reasons.value.merge).toEqual({ disabled: false, code: null })
    expect(t.session.applySummary.value).toEqual({ kind: 'ahead', n: 2 })
  })
})

describe('gitWorktreeApply — summary word of the header', () => {
  it('merging, then conflict, remote pending, recovery and nothing; a committed range never makes the number', async () => {
    const t = setupSession({
      wt: {
        status: worktreeStatus({ gitState: { status: 'merging', rootWfDone: false, finalApprovalBound: false } }),
        results: mergeResults({ results: [mergeResultRow()] }),
      },
    })
    await open(t)
    expect(t.session.applySummary.value).toEqual({ kind: 'merging' })
    t.wt.db.status = worktreeStatus({ gitState: { status: 'conflict', rootWfDone: false, finalApprovalBound: false } })
    t.session.refresh()
    await settle()
    expect(t.session.applySummary.value).toEqual({ kind: 'conflict' })
    t.wt.db.status = worktreeStatus()
    t.session.refresh()
    await settle()
    expect(t.session.applySummary.value).toEqual({ kind: 'remote_pending', n: 1 })
    t.wt.db.results = mergeResults()
    t.wt.db.merge = manualMergeView({ aheadOfTarget: 0, recovery: true })
    t.session.refresh()
    await settle()
    expect(t.session.applySummary.value).toEqual({ kind: 'recovery' })
    t.wt.db.merge = manualMergeView({ aheadOfTarget: 0, canMerge: false, blocked: [{ code: 'nothing_to_merge', reason: null, details: noDetails() }] })
    t.session.refresh()
    await settle()
    expect(t.session.applySummary.value).toEqual({ kind: 'nothing' })
    expect(t.session.reasons.value.merge.code).toBe('nothing_to_merge')
    // The display-only committed range never makes the number.
    t.wt.db.status = worktreeStatus({ committed: { commitCount: 5, changedFileCount: 3 } })
    t.session.refresh()
    await settle()
    expect(t.session.applySummary.value).toEqual({ kind: 'nothing' })
  })
})
