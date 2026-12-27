import { describe, expect, it } from 'vitest'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import { createGitSourceFake, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { mountPanel } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'

// A run that stopped because the fetch around its push still failed names the cause from the run's detail.

function stopped(detail: string | null): GitExecution {
  return {
    ...newExecution('push', 'v0.2'),
    jobId: 'job-1',
    completed: ['commit', 'update', 'merge'],
    cursor: 3,
    status: 'stopped',
    error: 'git_error',
    detail,
  }
}

async function setup(execution: GitExecution) {
  const wt = createWorktreeSourceFake(
    {
      status: worktreeStatus({ files: [] }),
      merge: manualMergeView({ aheadOfTarget: 0 }),
      results: mergeResults({ results: [mergeResultRow()] }),
    },
    { loadExecution: async () => execution, startExecution: async () => execution },
  )
  const git = createGitSourceFake({ status: gitStatus({ pending: [] }) }, { worktree: wt.source })
  return mountPanel(git)
}

describe('fetch failure cause of a stopped run', () => {
  it('names a timeout and offers no settings fix', async () => {
    const w = await setup(stopped('timeout'))
    const reason = w.find('[data-test=git-stop-reason]')
    expect(reason.text()).toBe('원격 응답 없음')
    expect(reason.attributes('title')).toContain('원격 응답 없음(시간 초과) · 자동 재시도 후에도 실패')
    expect(reason.attributes('title')).toContain('git_error · timeout')
    expect(w.find('[data-test=git-fix-settings]').exists()).toBe(false)
    expect(w.find('[data-test=git-retry]').exists()).toBe(true)
  })

  it('sends an auth failure to the Git settings', async () => {
    const w = await setup(stopped('auth'))
    expect(w.find('[data-test=git-stop-reason]').text()).toContain('원격 인증 실패')
    expect(w.find('[data-test=git-fix-settings]').exists()).toBe(true)
  })

  it('keeps the generic wording for an unknown cause or none', async () => {
    for (const detail of ['unknown', null]) {
      const w = await setup(stopped(detail))
      expect(w.find('[data-test=git-stop-reason]').text()).toContain('원격에서 받지 못함')
      w.unmount()
    }
  })
})
