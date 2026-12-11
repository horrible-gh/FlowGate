import { describe, expect, it } from 'vitest'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import type { MergeRollbackView } from '@/features/git/types'
import { GIT_GROUP_ID, createGitSourceFake, type SourceCall } from '@testkit/seed/features/git/gitSourceFake'
import { mountPanel } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The local merge rollback preview and its done line stay on screen across the execution poll, which answers a new object each time.

const count = (fake: { calls: SourceCall[] }, method: string) => fake.calls.filter((call) => call.method === method).length

const rejected = (): GitExecution => ({
  ...newExecution('push', 'v0.2'),
  jobId: 'job-1',
  status: 'stopped',
  completed: ['commit', 'update', 'merge'],
  cursor: 3,
  error: 'push_rejected',
  pushReject: { kind: 'protected_branch', lines: ['remote: protected branch'], links: [] },
})

const view = (): MergeRollbackView => ({
  targetBranch: 'v0.2',
  available: true,
  reason: null,
  localTip: 'abc1234def567',
  commits: [{ sha: 'abc1234def567', subject: 'Merge Flow', merge: true, groupId: GIT_GROUP_ID, commitCount: 2 }],
  commitsTruncated: false,
  aheadCount: 3,
  otherFlows: [],
})

describe('local merge rollback across the execution poll', () => {
  it('keeps the preview open through polls, then keeps the done line through polls', async () => {
    const clock = fakeClock()
    const wt = createWorktreeSourceFake(
      {
        status: worktreeStatus({ files: [] }),
        merge: manualMergeView({ aheadOfTarget: 0 }),
        results: mergeResults({ results: [mergeResultRow()] }),
      },
      {
        loadExecution: async () => rejected(),
        loadMergeRollback: async () => view(),
        rollbackMerge: async () => ({ targetBranch: 'v0.2', removedCount: 3 }),
      },
    )
    const git = createGitSourceFake({}, { worktree: wt.source })
    const w = await mountPanel(git)
    const poll = async () => {
      const before = count(wt, 'loadExecution')
      await clock.advance(2600)
      await settle(2)
      expect(count(wt, 'loadExecution')).toBeGreaterThan(before)
    }

    await w.find('[data-test=git-reject-rollback]').trigger('click')
    await settle(2)
    expect(w.find('[data-test=git-rollback]').attributes('data-phase')).toBe('ask')
    await poll()
    await poll()
    expect(w.find('[data-test=git-rollback]').attributes('data-phase')).toBe('ask')
    expect(w.find('[data-test=git-rollback-commits]').text()).toContain('abc1234')

    await w.find('[data-test=git-rollback-confirm]').trigger('click')
    await settle(2)
    expect(wt.calls.filter((call) => call.method === 'rollbackMerge')[0]?.args).toEqual([GIT_GROUP_ID, 'v0.2', 'abc1234def567'])
    expect(w.find('[data-test=git-rollback]').attributes('data-phase')).toBe('done')
    await poll()
    await poll()
    expect(w.find('[data-test=git-rollback-done]').text()).toContain('v0.2')
    // The reject bar's rollback and retry buttons stay hidden after the rollback, as before the first poll.
    expect(w.find('[data-test=git-reject-rollback]').exists()).toBe(false)
    expect(w.find('[data-test=git-retry]').exists()).toBe(false)
  })
})
