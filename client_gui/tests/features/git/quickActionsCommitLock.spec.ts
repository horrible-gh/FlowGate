import { describe, expect, it } from 'vitest'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import { createGitSourceFake, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { mountPanel } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'

// A run that stopped in its commit step on a local git_error names the local failure, never the remote one.

function stoppedAtCommit(detail: string | null): GitExecution {
  return { ...newExecution('push', 'v0.2'), jobId: 'job-1', completed: [], cursor: 0, status: 'stopped', error: 'git_error', detail }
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

describe('commit step failure cause of a stopped run', () => {
  it('names the lock file in a short line and offers the status view, not the Git settings', async () => {
    const w = await setup(stoppedAtCommit('index_lock'))
    const reason = w.find('[data-test=git-stop-reason]')
    expect(reason.text()).toBe('커밋 실패 · 잠금 파일 남음')
    expect(reason.attributes('title')).toContain('커밋 실패 · 잠금 파일 남음 · 잠시 뒤 다시 시도')
    expect(w.find('[data-test=git-execution-steps] .st.bad').text()).toBe('커밋')
    expect(reason.text()).not.toContain('자동 정리 불가')
    expect(reason.text()).not.toContain('원격에서 받지 못함')
    expect(w.find('[data-test=git-fix-settings]').exists()).toBe(false)
    expect(w.find('[data-test=git-fix-status]').exists()).toBe(true)
  })

  it('says a commit failure for any other or no cause', async () => {
    for (const detail of ['unknown', null]) {
      const w = await setup(stoppedAtCommit(detail))
      const text = w.find('[data-test=git-stop-reason]').text()
      expect(text).toContain('커밋 실패')
      expect(text).not.toContain('원격에서 받지 못함')
      w.unmount()
    }
  })
})
