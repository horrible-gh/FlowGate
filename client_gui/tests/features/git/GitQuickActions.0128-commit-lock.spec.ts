// flowgate.v02test.0128 F128-3 — a run that stopped in its COMMIT step on git_error failed locally (a workspace lock
// file the server could not prove unused, a timeout, ...): it names that, never 「원격에서 받지 못함」 (F57).
import { afterEach, describe, it, expect, vi } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { DesignerGitPanel } from '@/features/git'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import { createFakeGitSource, G, P, status } from './fakeGitSource'
import { createFakeWorktreeSource, worktreeStatus, manualMergeView, mergeResults, mergeResultRow } from './fakeWorktreeSource'
registerAppMessages(i18n)
let w: VueWrapper | null = null
afterEach(() => { w?.unmount(); document.body.innerHTML = ''; w = null })

function stoppedAtCommit(detail: string | null): GitExecution {
  return { ...newExecution('push', 'v0.2'), jobId: 'job-1', completed: [], cursor: 0,
    status: 'stopped', error: 'git_error', detail }
}

async function setup(execution: GitExecution) {
  i18n.global.locale.value = 'ko'
  const wt = createFakeWorktreeSource({
    status: worktreeStatus({ files: [] }),
    merge: manualMergeView({ aheadOfTarget: 0 }),
    results: mergeResults({ results: [mergeResultRow()] }),
  }, { loadExecution: vi.fn(async () => execution), startExecution: vi.fn(async () => execution) })
  const fake = createFakeGitSource({ status: status({ pending: [] }) }, { worktree: wt.source })
  w = mount(DesignerGitPanel, { props: { projectId: P, flow: { groupId: G, name: 'Flow' }, source: fake.source, readOnly: false }, attachTo: document.body, global: { plugins: [i18n] } })
  await flushPromises()
}

describe('0128 commit step failure cause', () => {
  it('names the lock file in a short line and offers the status view, not the Git settings', async () => {
    await setup(stoppedAtCommit('index_lock'))
    const reason = w!.find('[data-test=git-stop-reason]')
    expect(reason.text()).toContain('커밋에서 멈춤')
    expect(reason.text()).toContain('커밋 실패 · 잠금 파일 남음 · 잠시 뒤 다시 시도')
    expect(reason.text()).not.toContain('자동 정리 불가')
    expect(reason.text()).not.toContain('원격에서 받지 못함')
    expect(w!.find('[data-test=git-fix-settings]').exists()).toBe(false)
    expect(w!.find('[data-test=git-fix-status]').exists()).toBe(true)
  })
  it('says a commit failure for any other or no cause', async () => {
    for (const detail of ['unknown', null]) {
      w?.unmount()
      await setup(stoppedAtCommit(detail))
      const text = w!.find('[data-test=git-stop-reason]').text()
      expect(text).toContain('커밋 실패')
      expect(text).not.toContain('원격에서 받지 못함')
    }
  })
})
