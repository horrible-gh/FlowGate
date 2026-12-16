import { afterEach, describe, expect, it } from 'vitest'
import type { ProjectGitStatus } from '@/features/project'
import type { ManualMergeView, WorktreeStatus } from '@/features/git/types'
import { createGitSession } from '@/features/git/gitSession'
import { createGitWorktreeSession } from '@/features/git/gitWorktreeSession'
import { createGitSourceFake, gitError, gitNetworkError, gitStatus, manualSleep } from '@testkit/seed/features/git/gitSourceFake'
import { manualMergeView, noDetails, worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import {
  alwaysAnswer,
  argsOf,
  countOf,
  disposeSessions,
  FLOW,
  G,
  holdAnswer,
  openFlow,
  P,
  readCounts,
  setupSession,
  type Recorded,
} from '@testkit/seed/features/git/worktreeSessionFixture'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const G2 = 'p.m.0002'

// The source's own answer to the next call of `method`, passed through `change`; the call is recorded once.
function answerWith(rec: Recorded, method: string, change: (answer: any) => unknown): void {
  rec.once(method, async (...args: unknown[]) => {
    const at = rec.calls.length
    const pending = rec.source[method](...args)
    rec.calls.splice(at, 1)
    return change(await pending)
  })
}

const blockedByUncommitted = () =>
  manualMergeView({
    canMerge: false,
    aheadOfTarget: 2,
    blocked: [{ code: 'uncommitted_changes', reason: null, details: noDetails({ count: 1 }) }],
  })

afterEach(() => {
  disposeSessions()
})

describe('gitWorktreeSession — gate and first reads', () => {
  it('nothing is read before the first git/status answer; once Git is on, status, merge and results are read once each', async () => {
    const answer = deferred<ProjectGitStatus | null>()
    const t = setupSession()
    t.fake.once('loadStatus', () => answer.promise)
    await openFlow(t)
    expect(t.git.state.statusLoad).toBe('loading')
    expect(t.session.gateOpen.value).toBe(false)
    expect(readCounts(t)).toEqual({ status: 0, merge: 0, results: 0, list: 0 })
    answer.resolve(gitStatus())
    await settle()
    expect(t.session.gateOpen.value).toBe(true)
    expect(readCounts(t)).toEqual({ status: 1, merge: 1, results: 1, list: 0 })
    expect(argsOf(t.wt, 'loadManualMerge')).toContainEqual([G, null])
    // The default target answer picks the selection; the area starts folded.
    expect(t.session.state.mergeTarget).toBe('v0.2')
    expect(t.session.state.status?.worktreeToken).toBe('wt-1')
    expect(t.session.state.filesOpen).toBe(false)
  })

  it('Git off and a failed git/status read never read the worktree', async () => {
    const off = setupSession({ gitStatus: gitStatus({ enabled: false }) })
    await openFlow(off)
    expect(off.session.gateOpen.value).toBe(false)
    expect(readCounts(off)).toEqual({ status: 0, merge: 0, results: 0, list: 0 })

    const failed = setupSession()
    alwaysAnswer(failed.fake, 'loadStatus', async () => {
      throw gitError(500, 'git_error')
    })
    await openFlow(failed)
    expect(failed.git.state.statusLoad).toBe('error')
    expect(readCounts(failed)).toEqual({ status: 0, merge: 0, results: 0, list: 0 })
  })

  it('no active Flow, or a source without a worktree, reads nothing', async () => {
    const noFlow = setupSession()
    await openFlow(noFlow, null)
    expect(readCounts(noFlow)).toEqual({ status: 0, merge: 0, results: 0, list: 0 })

    const fake = createGitSourceFake()
    const git = createGitSession({ source: fake.source, sleep: manualSleep().sleep })
    const session = createGitWorktreeSession({ git, source: fake.source })
    git.setContext(P, FLOW)
    await settle()
    expect(git.state.statusLoad).toBe('ready')
    expect(session.gateOpen.value).toBe(false)
    session.dispose()
    git.dispose()
  })

  it('Git turned on by a later read is when the first reads go out', async () => {
    const t = setupSession({ gitStatus: gitStatus({ enabled: false }) })
    await openFlow(t)
    expect(readCounts(t)).toEqual({ status: 0, merge: 0, results: 0, list: 0 })
    t.fake.db.status = gitStatus()
    await t.git.refresh()
    await settle()
    expect(readCounts(t)).toEqual({ status: 1, merge: 1, results: 1, list: 0 })
  })

  it('a failed re-read closes the gate: server values go, a late status answer is dropped, typed text stays', async () => {
    const t = setupSession()
    await openFlow(t)
    t.session.setMessage('feat: kept')
    t.session.toggleFiles()
    const late = deferred<WorktreeStatus>()
    t.wt.once('loadStatus', () => late.promise)
    t.session.refresh()
    await settle()
    t.fake.once('loadStatus', async () => {
      throw gitError(500, 'git_error')
    })
    await t.git.refresh()
    await settle()
    expect(t.session.gateOpen.value).toBe(false)
    expect(t.session.state.status).toBeNull()
    expect(t.session.state.merge).toBeNull()
    late.resolve(worktreeStatus({ worktreeToken: 'wt-late' }))
    await settle()
    expect(t.session.state.status).toBeNull()
    expect(t.session.state.message).toBe('feat: kept')
    expect(t.session.state.filesOpen).toBe(true)
  })

  it('a network failure of a status re-read keeps the last answer and says so; other failures clear it', async () => {
    const t = setupSession()
    await openFlow(t)
    t.wt.once('loadStatus', async () => {
      throw gitNetworkError()
    })
    t.session.refresh()
    await settle()
    expect(t.session.state.status?.worktreeToken).toBe('wt-1')
    expect(t.session.state.statusError).toBe('network')
    t.wt.once('loadStatus', async () => {
      throw gitError(500, 'git_error')
    })
    t.session.refresh()
    await settle()
    expect(t.session.state.status).toBeNull()
    expect(t.session.state.statusError).toBe('failed')
    t.session.refresh()
    await settle()
    expect(t.session.state.status?.worktreeToken).toBe('wt-1')
    expect(t.session.state.statusError).toBeNull()
  })
})

describe('gitWorktreeSession — context switch', () => {
  it('a Flow switch drops late status and merge answers and resets every screen state of the old Flow', async () => {
    const t = setupSession()
    await openFlow(t)
    t.session.toggleFiles()
    t.session.toggleSearch()
    t.session.setSearch('a.ts')
    t.session.setSelected('src/a.ts', true)
    t.session.setMessage('feat: lost')
    const e1 = deferred<WorktreeStatus>()
    const e8 = deferred<ManualMergeView>()
    t.wt.once('loadStatus', () => e1.promise)
    t.wt.once('loadManualMerge', () => e8.promise)
    t.session.refresh()
    await settle()
    await openFlow(t, { groupId: G2, name: '다른 Flow' })
    expect(t.session.state.filesOpen).toBe(false)
    expect(t.session.state.searchOpen).toBe(false)
    expect(t.session.state.search).toBe('')
    expect(t.session.state.selected).toEqual([])
    expect(t.session.state.message).toBe('')
    expect(t.session.state.mergeTarget).toBe('v0.2')
    const after = t.session.state.status
    e1.resolve(worktreeStatus({ worktreeToken: 'wt-old-flow', groupId: G }))
    e8.resolve(manualMergeView({ aheadOfTarget: 99 }))
    await settle()
    expect(t.session.state.status).toEqual(after)
    expect(t.session.state.merge?.aheadOfTarget).toBe(1)
    // The new Flow was read with its own group id.
    expect(argsOf(t.wt, 'loadStatus').at(-1)?.[0]).toBe(G2)
  })
})

describe('gitWorktreeSession — answer order', () => {
  it('a read sent before a write never covers the status the write returned', async () => {
    const t = setupSession()
    await openFlow(t)
    const read = deferred<WorktreeStatus>()
    t.wt.once('loadStatus', () => read.promise)
    t.session.refresh()
    await settle()
    await t.session.stagePath('src/a.ts')
    const afterWrite = t.session.state.status?.worktreeToken
    expect(afterWrite).not.toBe('wt-1')
    expect(t.session.state.status?.files[0].staged).toBe('M')
    read.resolve(worktreeStatus())
    await settle()
    expect(t.session.state.status?.worktreeToken).toBe(afterWrite)
    expect(t.session.state.status?.files[0].staged).toBe('M')
  })

  it('a refresh during a write is held and sent once after the write answered', async () => {
    const t = setupSession()
    await openFlow(t)
    const write = holdAnswer(t.wt, 'stage')
    const before = readCounts(t)
    const pending = t.session.stagePath('src/a.ts')
    await settle()
    expect(t.session.state.busy).toBe('stage')
    t.session.refresh()
    t.session.refresh()
    await settle()
    expect(readCounts(t).status).toBe(before.status)
    write.release()
    await pending
    await settle()
    expect(readCounts(t).status).toBe(before.status + 1)
    expect(readCounts(t).results).toBe(before.results + 1)
    // The fingerprint changed too: one merge judgment read, not two.
    expect(readCounts(t).merge).toBe(before.merge + 1)
  })

  it('a merge judgment sent before a write and answered after it is dropped; the new one applies', async () => {
    const t = setupSession()
    await openFlow(t)
    const old = deferred<ManualMergeView>()
    t.wt.once('loadManualMerge', () => old.promise)
    t.session.refresh()
    await settle()
    t.wt.db.merge = manualMergeView({ aheadOfTarget: 3 })
    await t.session.stagePath('src/a.ts')
    await settle()
    expect(t.session.state.merge?.aheadOfTarget).toBe(3)
    old.resolve(manualMergeView({ aheadOfTarget: 7 }))
    await settle()
    expect(t.session.state.merge?.aheadOfTarget).toBe(3)
  })
})

describe('gitWorktreeSession — dependents of the status fingerprint', () => {
  it('reverting the last uncommitted file reads the merge judgment again for the same target, and no results', async () => {
    const t = setupSession({ wt: { merge: blockedByUncommitted() } })
    await openFlow(t)
    expect(t.session.state.merge?.canMerge).toBe(false)
    const before = readCounts(t)
    t.wt.db.merge = manualMergeView({ aheadOfTarget: 2 })
    await t.session.revert('src/a.ts')
    await settle()
    expect(argsOf(t.wt, 'revert')).toContainEqual([G, ['src/a.ts'], 'wt-1'])
    expect(t.session.state.status?.files).toEqual([])
    expect(readCounts(t).merge).toBe(before.merge + 1)
    expect(argsOf(t.wt, 'loadManualMerge').at(-1)).toEqual([G, 'v0.2'])
    expect(t.session.state.merge?.canMerge).toBe(true)
    // The open Center Diff of this group reads again; the merge results are not read again.
    expect(t.refreshes).toEqual([{ groupId: G, closeCompare: false }])
    expect(readCounts(t).results).toBe(before.results)
    expect(readCounts(t).status).toBe(before.status)
  })

  it('removing a new file reads the merge judgment again the same way', async () => {
    const t = setupSession({
      wt: {
        status: worktreeStatus({
          files: [worktreeFile('n.ts', { inHead: false, unstaged: null, untracked: true, canRevert: false, canRemove: true })],
        }),
        merge: blockedByUncommitted(),
      },
    })
    await openFlow(t)
    t.wt.db.merge = manualMergeView()
    await t.session.remove('n.ts')
    await settle()
    expect(argsOf(t.wt, 'remove')).toContainEqual([G, ['n.ts'], 'wt-1'])
    expect(t.session.state.merge?.canMerge).toBe(true)
    expect(t.refreshes).toHaveLength(1)
  })

  it('the merge judgment is cleared while it is read again, and the target list stays', async () => {
    const t = setupSession()
    await openFlow(t)
    const next = deferred<ManualMergeView>()
    t.wt.once('loadManualMerge', () => next.promise)
    await t.session.stagePath('src/a.ts')
    await settle()
    expect(t.session.state.merge).toBeNull()
    expect(t.session.state.mergeLoad).toBe('loading')
    expect(t.session.state.mergeTargets.map((x) => x.name)).toEqual(['v0.2', 'release'])
    next.resolve(manualMergeView())
    await settle()
    expect(t.session.state.mergeLoad).toBe('ready')
  })

  it('a refused stage shows its notice and reads the status again, and nothing else', async () => {
    const t = setupSession()
    await openFlow(t)
    t.wt.once('stage', async () => {
      throw gitError(409, 'path_protected')
    })
    const before = readCounts(t)
    await t.session.stagePath('src/a.ts')
    await settle()
    expect(t.session.state.notices.files).toEqual({ code: 'path_protected', tone: 'error' })
    expect(readCounts(t)).toEqual({ ...before, status: before.status + 1 })
    expect(t.refreshes).toEqual([])
  })

  it('worktree_changed reads the status again without resending; a changed fingerprint then reads the merge judgment', async () => {
    const t = setupSession()
    await openFlow(t)
    // Someone changed the workspace behind the screen.
    t.wt.db.status = { ...t.wt.db.status, worktreeToken: 'wt-ext', head: 'h2' }
    const before = readCounts(t)
    await t.session.stagePath('src/a.ts')
    await settle()
    expect(countOf(t.wt, 'stage')).toBe(1)
    expect(t.session.state.notices.files?.code).toBe('worktree_changed')
    expect(readCounts(t).status).toBe(before.status + 1)
    expect(t.session.state.status?.worktreeToken).toBe('wt-ext')
    expect(readCounts(t).merge).toBe(before.merge + 1)
    expect(t.refreshes).toEqual([{ groupId: G, closeCompare: false }])
  })

  it('a status_error answer (changed, status unknown) reads the status again', async () => {
    const t = setupSession()
    await openFlow(t)
    answerWith(t.wt, 'stage', (answer: { status: unknown; statusError: unknown }) => ({
      ...answer,
      status: null,
      statusError: 'status_unavailable',
    }))
    const before = readCounts(t)
    await t.session.stagePath('src/a.ts')
    await settle()
    expect(readCounts(t).status).toBe(before.status + 1)
    expect(t.session.state.status?.files[0].staged).toBe('M')
  })
})
