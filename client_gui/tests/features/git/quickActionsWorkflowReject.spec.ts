import { describe, expect, it } from 'vitest'
import { DesignerGitPanel } from '@/features/git'
import { newExecution, type GitExecution, type GitPushReject } from '@/features/git/gitExecution'
import { mountApp } from '@testkit/mount/mountApp'
import { click, q, serveGitPanelRoutes, text } from '@testkit/seed/features/git/gitPanelScreen'
import { GIT_GROUP_ID, GIT_PROJECT_ID, createGitSourceFake } from '@testkit/seed/features/git/gitSourceFake'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { settle } from '@testkit/time/settle'

// A push that GitHub refused for a missing token permission names that permission; its window has the refusal's lines and what to turn on.

const LINE = '! [remote rejected] v0.2 -> v0.2 (refusing to allow a Personal Access Token to create or update workflow `.github/workflows/ci.yml` without `workflow` scope)'

const rejected = (kind: GitPushReject['kind']): GitExecution => ({
  ...newExecution('push', 'v0.2'),
  jobId: 'job-1',
  status: 'stopped',
  completed: ['commit', 'update', 'merge'],
  cursor: 3,
  error: 'push_rejected',
  pushReject: { kind, lines: [LINE], links: [] },
})

async function setup(kind: GitPushReject['kind'], locale: 'ko' | 'en' = 'ko') {
  const wt = createWorktreeSourceFake(
    {
      status: worktreeStatus({ files: [] }),
      merge: manualMergeView({ aheadOfTarget: 0 }),
      results: mergeResults({ results: [mergeResultRow()] }),
    },
    { loadExecution: async () => rejected(kind) },
  )
  const git = createGitSourceFake({}, { worktree: wt.source })
  serveGitPanelRoutes()
  const { wrapper } = await mountApp(DesignerGitPanel, {
    props: { projectId: GIT_PROJECT_ID, flow: { groupId: GIT_GROUP_ID, name: 'Flow' }, source: git.source, readOnly: false },
    locale,
  })
  await settle(2)
  return wrapper
}

describe('workflow permission push reject', () => {
  it('names the missing Workflows permission and keeps the same buttons', async () => {
    const w = await setup('workflow')
    expect(w.find('[data-test=git-stop-reason]').text()).toBe('푸시 거절됨 · 토큰에 Workflows 권한 없음')
    expect(q('git-reject-same')).toBeNull()
    expect(w.find('[data-test=git-reject-rollback]').exists()).toBe(true)
    expect(w.find('[data-test=git-retry]').text()).toBe('다시 푸시')
    expect(w.find('[data-test=git-fix-settings]').exists()).toBe(false)
    await click('git-reject-open')
    expect(text('git-error-title')).toBe('푸시 거절됨 · 토큰에 Workflows 권한 없음')
    expect(text('git-reject-same')).toBe('GitHub 토큰에서 Workflows 권한을 켠 뒤 [다시 푸시]')
    expect(text('git-reject-lines')).toContain('without `workflow` scope')
    expect(q('git-reject-link')).toBeNull()
  })

  it('says the same in English', async () => {
    const w = await setup('workflow', 'en')
    expect(w.find('[data-test=git-stop-reason]').text()).toContain('Push rejected · token lacks the Workflows permission')
    await click('git-reject-open')
    expect(text('git-reject-same')).toBe('Turn on the Workflows permission of the GitHub token, then [Push again]')
  })

  it('shows the other kind with its lines alone', async () => {
    const w = await setup('other')
    expect(w.find('[data-test=git-stop-reason]').text()).toContain('푸시 거절됨 · 원격이 거절함')
    await click('git-reject-open')
    expect(text('git-reject-lines')).toContain('remote rejected')
    expect(q('git-reject-same')).toBeNull()
  })
})
