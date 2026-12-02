// flowgate.v02test.0120 — a server run that stopped because the fetch around its push still failed after the
// server's own retries names the cause (the run's detail), not one generic 「인증 정보나 네트워크 확인」.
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

function stopped(detail: string | null): GitExecution {
  return { ...newExecution('push', 'v0.2'), jobId: 'job-1', completed: ['commit', 'update', 'merge'], cursor: 3,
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

describe('0120 fetch failure cause', () => {
  it('names a timeout and offers no settings fix', async () => {
    await setup(stopped('timeout'))
    const reason = w!.find('[data-test=git-stop-reason]')
    expect(reason.text()).toContain('푸시에서 멈춤')
    expect(reason.text()).toContain('원격 응답 없음(시간 초과)')
    expect(reason.attributes('title')).toContain('git_error · timeout')
    expect(w!.find('[data-test=git-fix-settings]').exists()).toBe(false)
    expect(w!.find('[data-test=git-retry]').exists()).toBe(true)
  })
  it('sends an auth failure to the Git settings', async () => {
    await setup(stopped('auth'))
    expect(w!.find('[data-test=git-stop-reason]').text()).toContain('원격 인증 실패')
    expect(w!.find('[data-test=git-fix-settings]').exists()).toBe(true)
  })
  it('keeps the generic wording for an unknown cause or none', async () => {
    for (const detail of ['unknown', null]) {
      w?.unmount()
      await setup(stopped(detail))
      expect(w!.find('[data-test=git-stop-reason]').text()).toContain('원격에서 받지 못함')
    }
  })
})
