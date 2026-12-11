import { afterEach, describe, expect, it } from 'vitest'
import { createGitSession, type GitSession } from '@/features/git/gitSession'
import { callsOf, countOf, GROUP, PROJECT } from '@testkit/seed/features/git/gitPanelScreen'
import { createGitSourceFake, gitError, gitStatus, manualSleep, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { settle } from '@testkit/time/settle'

// An open update (update) conflict session is always resolvable in the conflict card, also when git/status
// has no conflict row for it (only the worktree status names the session).
let session: GitSession | null = null
afterEach(() => {
  session?.dispose()
  session = null
})

async function open(fake: ReturnType<typeof createGitSourceFake>) {
  session = createGitSession({ source: fake.source, sleep: manualSleep().sleep })
  session.setContext(PROJECT, { groupId: GROUP, name: 'f' })
  await settle()
  return session
}

describe('conflict card of an open update session that git/status has no row for', () => {
  it('shows the conflict card with the session id, reads its files and aborts that session', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [] }) })
    const s = await open(fake)
    expect(s.groupCard.value).toBeNull()
    s.adoptOpenSession({ groupId: GROUP, mergeId: 553, kind: 'group_update' })
    expect(s.groupCard.value).toBe('conflict')
    expect(s.pendingRow.value).toMatchObject({ groupId: GROUP, status: 'conflict', mergeId: 553, reviewState: null })
    await settle()
    expect(callsOf(fake, 'fetchConflicts').at(-1)).toEqual([GROUP, 553])
    expect(s.badge.value).toEqual({ tone: 'danger', text: '!' })
    // The fake's conflicts answer is for merge 7: until the answer is this session's, no action is offered.
    expect(s.conflictActionable.value).toBe(false)
  })

  it('the card goes when worktree status no longer names the session', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [] }) })
    const s = await open(fake)
    s.adoptOpenSession({ groupId: GROUP, mergeId: 553, kind: 'group_update' })
    await settle()
    const reads = countOf(fake, 'loadStatus')
    s.adoptOpenSession(null)
    expect(s.groupCard.value).toBeNull()
    await settle()
    // git/status is read again for what is true now, once.
    expect(countOf(fake, 'loadStatus')).toBe(reads + 1)
    expect(s.state.conflict).toBeNull()
    // The same answer again changes nothing and reads nothing.
    s.adoptOpenSession(null)
    await settle()
    expect(countOf(fake, 'loadStatus')).toBe(reads + 1)
  })

  it('a session of another Flow or of another kind makes no card', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [] }) })
    const s = await open(fake)
    s.adoptOpenSession({ groupId: 'p.m.0002', mergeId: 553, kind: 'group_update' })
    expect(s.groupCard.value).toBeNull()
    for (const kind of ['branch_merge', 'graph_attempt_merge', 'tr_revert', 'merge']) {
      s.adoptOpenSession({ groupId: GROUP, mergeId: 553, kind })
      expect(s.groupCard.value, kind).toBeNull()
    }
  })

  it('a conflict row that git/status does give stays the one shown', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    const s = await open(fake)
    const reads = countOf(fake, 'loadStatus')
    s.adoptOpenSession({ groupId: GROUP, mergeId: 7, kind: 'group_update' })
    await settle()
    expect(s.pendingRow.value?.mergeId).toBe(7)
    expect(s.groupCard.value).toBe('conflict')
    expect(s.conflictActionable.value).toBe(true)
    // Nothing changed on the card: no extra read.
    expect(countOf(fake, 'loadStatus')).toBe(reads)
  })

  it('a held (waiting) row gives way to the open update conflict, as the server names it', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null })] }) })
    const s = await open(fake)
    expect(s.groupCard.value).toBe('hold')
    s.adoptOpenSession({ groupId: GROUP, mergeId: 553, kind: 'group_update' })
    expect(s.groupCard.value).toBe('conflict')
    expect(s.pendingRow.value?.mergeId).toBe(553)
  })

  it('a session that already ended (404 on its files) is not an error: the name is dropped and Git is read again', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [] }) })
    const s = await open(fake)
    fake.once('fetchConflicts', async () => {
      throw gitError(404, 'not_found')
    })
    const reads = countOf(fake, 'loadStatus')
    s.adoptOpenSession({ groupId: GROUP, mergeId: 553, kind: 'group_update' })
    await settle()
    expect(s.state.notices.conflict).toBeUndefined()
    expect(s.state.openSession).toBeNull()
    expect(s.groupCard.value).toBeNull()
    expect(s.state.conflictLoad).toBe('idle')
    // The adopt read plus the one read after the 404, and no loop.
    expect(countOf(fake, 'loadStatus')).toBe(reads + 2)
  })

  it('a 404 on the files of a conflict row that git/status does give is still shown as an error', async () => {
    const fake = createGitSourceFake(
      { status: gitStatus({ pending: [pendingRow()] }) },
      {
        fetchConflicts: async () => {
          throw gitError(404, 'not_found')
        },
      },
    )
    const s = await open(fake)
    expect(s.state.conflictLoad).toBe('error')
    expect(s.state.notices.conflict).toMatchObject({ code: 'failed', params: { code: 'not_found' } })
  })
})
