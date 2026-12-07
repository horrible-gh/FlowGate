// flowgate.v02test.0144 — a push GitHub refused because the token lacks the Workflows permission
// (`pushReject.kind = 'workflow'`): the stop line names it and the note says to turn the permission on, then
// [다시 푸시]. Buttons, reject lines and the other kinds stay as in 0161.
import { afterEach, describe, it, expect } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { DesignerGitPanel } from '@/features/git'
import { newExecution, type GitExecution, type GitPushReject } from '@/features/git/gitExecution'
import { createFakeGitSource, G, P } from './fakeGitSource'
import { createFakeWorktreeSource, worktreeStatus, manualMergeView, mergeResults, mergeResultRow } from './fakeWorktreeSource'
registerAppMessages(i18n)
let w: VueWrapper | null = null
afterEach(() => { w?.unmount(); document.body.innerHTML = ''; w = null })

const LINE = '! [remote rejected] v0.2 -> v0.2 (refusing to allow a Personal Access Token to create or update workflow `.github/workflows/ci.yml` without `workflow` scope)'
const rejected = (kind: GitPushReject['kind']): GitExecution => ({
  ...newExecution('push', 'v0.2'), jobId: 'job-1', status: 'stopped', completed: ['commit', 'update', 'merge'], cursor: 3,
  error: 'push_rejected', pushReject: { kind, lines: [LINE], links: [] },
})

async function setup(kind: GitPushReject['kind'], locale = 'ko') {
  i18n.global.locale.value = locale
  const wt = createFakeWorktreeSource({
    status: worktreeStatus({ files: [] }),
    merge: manualMergeView({ aheadOfTarget: 0 }),
    results: mergeResults({ results: [mergeResultRow()] }),
  }, { loadExecution: async () => rejected(kind) })
  const fake = createFakeGitSource({}, { worktree: wt.source })
  w = mount(DesignerGitPanel, { props: { projectId: P, flow: { groupId: G, name: 'Flow' }, source: fake.source, readOnly: false }, attachTo: document.body, global: { plugins: [i18n] } })
  await flushPromises()
  return w
}

describe('0144 workflow permission push reject', () => {
  it('names the missing Workflows permission and keeps the same buttons', async () => {
    const v = await setup('workflow')
    expect(v.find('[data-test=git-stop-reason]').text()).toContain('푸시 거절됨 · 토큰에 Workflows 권한 없음')
    expect(v.find('[data-test=git-reject-same]').text()).toBe('GitHub 토큰에서 Workflows 권한을 켠 뒤 [다시 푸시]')
    expect(v.find('[data-test=git-reject-rollback]').exists()).toBe(true)
    expect(v.find('[data-test=git-retry]').text()).toBe('다시 푸시')
    expect(v.find('[data-test=git-fix-settings]').exists()).toBe(false)
    expect(v.find('[data-test=git-reject-lines]').text()).toContain('without `workflow` scope')
  })

  it('says the same in English', async () => {
    const v = await setup('workflow', 'en')
    expect(v.find('[data-test=git-stop-reason]').text()).toContain('Push rejected · token lacks the Workflows permission')
    expect(v.find('[data-test=git-reject-same]').text()).toBe('Turn on the Workflows permission of the GitHub token, then [Push again]')
  })

  it('leaves the other kind as before', async () => {
    const v = await setup('other')
    expect(v.find('[data-test=git-stop-reason]').text()).toContain('푸시 거절됨 · 원격이 거절함')
    expect(v.find('[data-test=git-reject-same]').text()).toBe('다시 시도해도 같은 이유로 거절됩니다')
  })
})
