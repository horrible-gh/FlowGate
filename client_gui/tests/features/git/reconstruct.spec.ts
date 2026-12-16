import { describe, expect, it } from 'vitest'
import { createGitSession } from '@/features/git/gitSession'
import { createGitWorktreeSession } from '@/features/git/gitWorktreeSession'
import { GIT_GROUP_ID, GIT_PROJECT_ID, createGitSourceFake, gitError, gitStatus, pendingRow, type SourceCall } from '@testkit/seed/features/git/gitSourceFake'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { settle } from '@testkit/time/settle'

// Conflict reconstruction: the selected conflict is aborted first, and nothing is rebuilt after an abort that did not go through.

const count = (fake: { calls: SourceCall[] }, method: string) => fake.calls.filter((call) => call.method === method).length

async function setup(order: string[] = []) {
  const wt = createWorktreeSourceFake(
    { status: worktreeStatus({ files: [] }), merge: manualMergeView({ aheadOfTarget: 0 }) },
    {
      reconstruct: async () => {
        order.push('reconstruct')
        return { status: 'updated', mergeId: null }
      },
      updateFromBase: async () => ({ status: 'no_change', mergeId: null }),
    },
  )
  const fake = createGitSourceFake(
    { status: gitStatus({ pending: [pendingRow()] }) },
    {
      abortMerge: async () => {
        order.push('abort')
      },
      worktree: wt.source,
    },
  )
  const git = createGitSession({ source: fake.source })
  const session = createGitWorktreeSession({ git, source: fake.source })
  git.setContext(GIT_PROJECT_ID, { groupId: GIT_GROUP_ID, name: 'Flow' })
  await settle(2)
  return { wt, fake, git, session, order }
}

describe('conflict reconstruction', () => {
  it('aborts the selected conflict before reconstructing the same group', async () => {
    const t = await setup()
    await t.session.reconstruct()
    expect(t.fake.calls.filter((call) => call.method === 'abortMerge').map((call) => call.args)).toEqual([[GIT_GROUP_ID, expect.any(Number)]])
    expect(t.wt.calls.filter((call) => call.method === 'reconstruct').map((call) => call.args)).toEqual([[GIT_GROUP_ID]])
    expect(t.order).toEqual(['abort', 'reconstruct'])
    expect(count(t.wt, 'commit')).toBe(0)
  })

  it('does not reconstruct when the abort fails', async () => {
    const t = await setup()
    t.fake.once('abortMerge', async () => {
      throw gitError(409, 'abort_failed')
    })
    await t.session.reconstruct()
    expect(count(t.wt, 'reconstruct')).toBe(0)
  })

  it('fences a context switch while the abort is pending', async () => {
    const t = await setup()
    let finish!: () => void
    t.fake.once('abortMerge', () => new Promise<void>((resolve) => { finish = resolve }))
    const pending = t.session.reconstruct()
    t.git.setContext(GIT_PROJECT_ID, { groupId: 'other', name: 'Other' })
    await settle(2)
    finish()
    await pending
    expect(count(t.wt, 'reconstruct')).toBe(0)
  })
})
