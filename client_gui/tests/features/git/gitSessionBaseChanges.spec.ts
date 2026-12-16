import { afterEach, describe, expect, it } from 'vitest'
import { createGitSession, type GitSession } from '@/features/git/gitSession'
import {
  GIT_GROUP_ID,
  GIT_PROJECT_ID,
  conflictSession,
  createGitSourceFake,
  gitError,
  gitStatus,
  manualSleep,
  pendingRow,
} from '@testkit/seed/features/git/gitSourceFake'
import { settle } from '@testkit/time/settle'

// Git session rules for the uncommitted Base changes, the badge and the windows.

type Fake = ReturnType<typeof createGitSourceFake>

let session: GitSession | null = null

afterEach(() => {
  session?.dispose()
  session = null
})

const flush = () => settle(5)

// The arguments of every call of one source method, in call order.
const callsOf = (fake: Fake, method: string) => fake.calls.filter((call) => call.method === method).map((call) => call.args)
const countOf = (fake: Fake, method: string) => callsOf(fake, method).length

async function open(fake: Fake, opts: { sleep?: (ms: number) => Promise<void> } = {}) {
  session = createGitSession({ source: fake.source, sleep: opts.sleep ?? manualSleep().sleep, now: () => new Date('2026-10-07T01:02:03Z') })
  session.setContext(GIT_PROJECT_ID, { groupId: GIT_GROUP_ID, name: '인증 오류 조사' })
  await flush()
  return session
}

describe('uncommitted Base changes', () => {
  it('counts tracked + new files exactly and commits both lists', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({
        baseDirty: { files: ['a.ts', 'b.ts'], mergeInProgress: false, aiRun: false },
        baseUntracked: { files: ['n.md'], truncated: false, total: null },
      }),
    })
    const s = await open(fake)
    expect(s.dirtyView.value).toMatchObject({ stage: 1, count: 3, blockReason: null })
    expect(s.badge.value).toEqual({ tone: 'count', text: '3' })
    s.setCommitMessage('fix: base')
    fake.db.status = gitStatus()
    await s.commit()
    expect(callsOf(fake, 'baseCommit')).toContainEqual([GIT_PROJECT_ID, 'fix: base', ['a.ts', 'b.ts', 'n.md']])
    expect(s.state.commitMessage).toBe('')
    expect(s.dirtyView.value).toBeNull()
  })

  it('revert all reverts tracked then removes new files', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({
        baseDirty: { files: ['a.ts'], mergeInProgress: false, aiRun: false },
        baseUntracked: { files: ['n.md'], truncated: false, total: null },
      }),
    })
    const s = await open(fake)
    await s.revertAll()
    expect(callsOf(fake, 'baseRevert')).toContainEqual([GIT_PROJECT_ID, ['a.ts']])
    expect(callsOf(fake, 'baseRemove')).toContainEqual([GIT_PROJECT_ID, ['n.md']])
  })

  it('a failed revert request stops before anything is deleted; partial file errors are counted', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({
        baseDirty: { files: ['a.ts'], mergeInProgress: false, aiRun: false },
        baseUntracked: { files: ['n.md'], truncated: false, total: null },
      }),
    })
    fake.once('baseRevert', async () => {
      throw gitError(409, 'invalid_state')
    })
    const s = await open(fake)
    await s.revertAll()
    expect(callsOf(fake, 'baseRemove')).toEqual([])
    fake.once('baseRevert', async () => ({ results: [{ path: 'a.ts', result: 'error' }], remaining: ['a.ts'] }))
    await s.revertAll()
    expect(s.state.notices.dirty).toEqual({ code: 'partial_failed', params: { n: 1 } })
  })

  it('does not send an empty list', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ baseUntracked: { files: ['n.md'], truncated: false, total: null } }),
    })
    const s = await open(fake)
    await s.revertAll()
    expect(callsOf(fake, 'baseRevert')).toEqual([])
    expect(callsOf(fake, 'baseRemove')).toContainEqual([GIT_PROJECT_ID, ['n.md']])
  })

  it('stage 1 truncated: split count, "+" badge, commit / revert blocked, nothing sent', async () => {
    const untracked = Array.from({ length: 200 }, (_, i) => `gen/${i}.txt`)
    const fake = createGitSourceFake({
      status: gitStatus({
        baseDirty: { files: ['a.ts', 'b.ts', 'c.ts'], mergeInProgress: false, aiRun: false },
        baseUntracked: { files: untracked, truncated: true, total: null },
      }),
    })
    const s = await open(fake)
    expect(s.dirtyView.value).toMatchObject({ stage: 1, count: null, truncated: true, blockReason: 'truncated' })
    expect(s.badge.value).toEqual({ tone: 'count', text: '203+' })
    await s.commit()
    await s.revertAll()
    expect(callsOf(fake, 'baseCommit')).toEqual([])
    expect(callsOf(fake, 'baseRevert')).toEqual([])
    expect(callsOf(fake, 'baseRemove')).toEqual([])
  })

  it('stage 2 truncated with the all-scope source: exact total and the all-scope requests with the shown total', async () => {
    const untracked = Array.from({ length: 200 }, (_, i) => `gen/${i}.txt`)
    const fake = createGitSourceFake(
      {
        status: gitStatus({
          baseDirty: { files: ['a.ts'], mergeInProgress: false, aiRun: false },
          baseUntracked: { files: untracked, truncated: true, total: 250 },
        }),
      },
      {
        baseCommitAll: async () => ({ committed: true, remaining: [], remainingUntracked: [] }),
        baseRevertAll: async () => ({ results: [], remaining: [], remainingUntracked: [] }),
      },
    )
    const s = await open(fake)
    expect(s.dirtyView.value).toMatchObject({ stage: 2, count: 251, hiddenUntracked: 50, blockReason: null })
    expect(s.badge.value).toEqual({ tone: 'count', text: '251' })
    await s.commit()
    expect(callsOf(fake, 'baseCommitAll')).toContainEqual([GIT_PROJECT_ID, '', 250])
    await s.revertAll()
    // One request for tracked + every new file; the stage-1 pair is not used.
    expect(callsOf(fake, 'baseRevertAll')).toContainEqual([GIT_PROJECT_ID, ['a.ts'], 250])
    expect(callsOf(fake, 'baseRevert')).toEqual([])
    expect(callsOf(fake, 'baseRemove')).toEqual([])
  })

  it('stage 2: a total mismatch on revert-all changes nothing, tracked files included', async () => {
    const fake = createGitSourceFake(
      {
        status: gitStatus({
          baseDirty: { files: ['a.ts', 'b.ts'], mergeInProgress: false, aiRun: false },
          baseUntracked: { files: ['n.md'], truncated: true, total: 300 },
        }),
      },
      {
        baseCommitAll: async () => ({ committed: true, remaining: [], remainingUntracked: [] }),
        baseRevertAll: async () => {
          throw gitError(409, 'untracked_total_mismatch')
        },
      },
    )
    const s = await open(fake)
    const reads = countOf(fake, 'loadStatus')
    await s.revertAll()
    expect(callsOf(fake, 'baseRevertAll')).toHaveLength(1)
    expect(callsOf(fake, 'baseRevertAll')).toContainEqual([GIT_PROJECT_ID, ['a.ts', 'b.ts'], 300])
    // No tracked revert went out before (or after) the refused all-scope request.
    expect(callsOf(fake, 'baseRevert')).toEqual([])
    expect(callsOf(fake, 'baseRemove')).toEqual([])
    expect(s.state.notices.dirty).toEqual({ code: 'untracked_changed' })
    expect(countOf(fake, 'loadStatus')).toBe(reads + 1)
  })

  it('stage 2: a total mismatch refusal re-reads and asks again', async () => {
    const fake = createGitSourceFake(
      {
        status: gitStatus({ baseUntracked: { files: ['n.md'], truncated: true, total: 300 } }),
      },
      {
        baseCommitAll: async () => {
          throw gitError(409, 'untracked_total_mismatch')
        },
        baseRevertAll: async () => ({ results: [], remaining: [], remainingUntracked: [] }),
      },
    )
    const s = await open(fake)
    const reads = countOf(fake, 'loadStatus')
    await s.commit()
    expect(s.state.notices.dirty).toEqual({ code: 'untracked_changed' })
    expect(countOf(fake, 'loadStatus')).toBe(reads + 1)
  })

  it('stage 2 total without all-scope actions in the source stays blocked (no invented request)', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ baseUntracked: { files: ['n.md'], truncated: true, total: 300 } }) })
    const s = await open(fake)
    expect(s.dirtyView.value).toMatchObject({ stage: 2, count: 300, blockReason: 'truncated' })
  })

  it('merge in progress hides the card; a Base AI run keeps it but blocks actions', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ baseDirty: { files: ['a.ts'], mergeInProgress: true, aiRun: false } }) })
    const s = await open(fake)
    expect(s.dirtyView.value).toBeNull()
    fake.db.status = gitStatus({ baseDirty: { files: ['a.ts'], mergeInProgress: false, aiRun: true } })
    await s.refresh()
    expect(s.dirtyView.value?.blockReason).toBe('ai_run')
  })

  it('tracked letters come from the Base diff, once per status generation, unknown on failure', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ baseDirty: { files: ['a.ts', '.env'], mergeInProgress: false, aiRun: false } }),
      fileLetters: { 'a.ts': 'A' },
    })
    const s = await open(fake)
    s.ensureFileStatus(['a.ts', '.env'])
    s.ensureFileStatus(['a.ts'])
    await flush()
    expect(callsOf(fake, 'loadBaseFileDiff')).toHaveLength(2)
    expect(s.state.fileStatus).toEqual({ 'a.ts': 'A', '.env': null })
    expect(s.state.notices.dirty).toBeUndefined()
    await s.refresh()
    expect(s.state.fileStatus).toEqual({})
  })

  it('readOnly blocks every action', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ baseDirty: { files: ['a.ts'], mergeInProgress: false, aiRun: false } }) })
    const s = await open(fake)
    s.setReadOnly(true)
    await s.commit()
    expect(callsOf(fake, 'baseCommit')).toEqual([])
  })
})

describe('badge priority and context', () => {
  it('danger > progress > count', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow()], baseDirty: { files: ['a.ts'], mergeInProgress: false, aiRun: false } }),
    })
    const s = await open(fake)
    expect(s.badge.value).toEqual({ tone: 'danger', text: '!' })
  })

  it('hold + dirty add up', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({
        pending: [pendingRow({ status: 'waiting', mergeId: null })],
        baseDirty: { files: ['a.ts', 'b.ts', 'c.ts'], mergeInProgress: false, aiRun: false },
      }),
    })
    const s = await open(fake)
    expect(s.badge.value).toEqual({ tone: 'count', text: '4' })
  })

  it('a late answer of the previous project does not overwrite the new one', async () => {
    let release: (value: unknown) => void = () => undefined
    const fake = createGitSourceFake()
    fake.once('loadStatus', () => new Promise((resolve) => (release = resolve)))
    session = createGitSession({ source: fake.source, sleep: manualSleep().sleep })
    session.setContext(GIT_PROJECT_ID, { groupId: GIT_GROUP_ID, name: 'f' })
    session.setContext('q', null)
    await flush()
    release(gitStatus({ baseBranch: 'stale' }))
    await flush()
    expect(session.state.projectId).toBe('q')
    expect(session.state.status?.baseBranch).toBe('v0.2')
  })

  it('a Flow switch closes the other group conflict window and keeps project windows', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    const s = await open(fake)
    s.openConflictWindow('충돌 해결')
    expect(s.state.windows.map((w) => w.id)).toEqual([`conflict:${GIT_GROUP_ID}:7`])
    s.setContext(GIT_PROJECT_ID, { groupId: 'p.m.0002', name: 'other' })
    await flush()
    expect(s.state.windows).toEqual([])
  })
})

describe('windows', () => {
  it('opens, minimizes, restores and closes; reopening restores the same window', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    const s = await open(fake)
    const reads = countOf(fake, 'fetchConflicts')
    s.openConflictWindow('충돌 해결')
    expect(countOf(fake, 'fetchConflicts')).toBe(reads + 1)
    const id = s.state.windows[0].id
    s.setWindowMinimized(id, true)
    expect(s.state.windows[0].minimized).toBe(true)
    s.openConflictWindow('충돌 해결')
    expect(s.state.windows).toHaveLength(1)
    expect(s.state.windows[0].minimized).toBe(false)
    s.setWindowMinimized(id, true)
    s.restoreWindow(id)
    expect(s.state.windows[0].minimized).toBe(false)
    s.closeWindow(id)
    expect(s.state.windows).toEqual([])
  })

  it('the conflict window goes away with the conflict', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }), conflicts: conflictSession(2) })
    const s = await open(fake)
    s.openConflictWindow('충돌 해결')
    fake.db.status = gitStatus()
    await s.refresh()
    expect(s.state.windows).toEqual([])
  })
})
