// flowgate.v02test.0128 — every remote git command is retried on the server; when the fetch of the update step
// still fails, the screen names why (the error's `cause`), on the individual action's line and on a run that
// passed the update step over, instead of the one generic 「원격에서 받지 못함 · 인증 정보나 네트워크 확인」.
import { afterEach, describe, it, expect } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { DesignerGitPanel } from '@/features/git'
import type { GitWorktreeSource } from '@/features/git/gitSource'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import { createFakeGitSource, G, P } from './fakeGitSource'
import { createFakeWorktreeSource, worktreeStatus, manualMergeView, mergeResults, mergeResultRow } from './fakeWorktreeSource'
registerAppMessages(i18n)
let w: VueWrapper | null = null
afterEach(() => { w?.unmount(); document.body.innerHTML = ''; w = null })

function fetchFailed(cause: string | null): Error {
  return Object.assign(new Error('git_error'), {
    isAxiosError: true,
    response: { status: 500, data: { ok: false, error: { code: 'git_error', message: 'server text never shown',
      details: cause ? { stage: 'fetch', cause } : {} } } },
  })
}
const done = () => ({ merge: manualMergeView({ aheadOfTarget: 0 }), results: mergeResults({ results: [mergeResultRow()] }) })
async function setup(extra: Partial<GitWorktreeSource>, seed: Parameters<typeof createFakeWorktreeSource>[0] = {}) {
  i18n.global.locale.value = 'ko'
  const wt = createFakeWorktreeSource({ status: worktreeStatus({ files: [] }), ...seed }, extra)
  const fake = createFakeGitSource({}, { worktree: wt.source })
  w = mount(DesignerGitPanel, { props: { projectId: P, flow: { groupId: G, name: 'Flow' }, source: fake.source, readOnly: false }, attachTo: document.body, global: { plugins: [i18n] } })
  await flushPromises()
}
const failing = (cause: string | null) => ({ updateFromBase: (async () => { throw fetchFailed(cause) }) as GitWorktreeSource['updateFromBase'] })

describe('0128 remote failure reason', () => {
  it('names the cause of an individual update that failed after the retries', async () => {
    await setup(failing('network'))
    await w!.find('[data-test=git-action-update]').trigger('click'); await flushPromises()
    const line = w!.find('[data-test=git-quick-notice-apply]')
    expect(line.text()).toContain('원격에 연결하지 못함')
    expect(line.text()).not.toContain('인증 정보나 네트워크 확인')
    expect(line.text()).toContain('git_error')
    expect(line.classes()).toContain('is-error')
  })
  it('names a timeout and an auth failure the same way', async () => {
    for (const [cause, words] of [['timeout', '원격 응답 없음(시간 초과)'], ['auth', '원격 인증 실패']]) {
      w?.unmount()
      await setup(failing(cause))
      await w!.find('[data-test=git-action-update]').trigger('click'); await flushPromises()
      expect(w!.find('[data-test=git-quick-notice-apply]').text()).toContain(words)
    }
  })
  it('keeps the generic wording when the server gave no known cause', async () => {
    for (const cause of ['unknown', null]) {
      w?.unmount()
      await setup(failing(cause))
      await w!.find('[data-test=git-action-update]').trigger('click'); await flushPromises()
      expect(w!.find('[data-test=git-quick-notice-apply]').text()).toContain('원격에서 받지 못함')
    }
  })
  it('says on the result line why a run passed the update step over', async () => {
    await setup(failing('network'), done())
    await w!.find('[data-test=git-execute]').trigger('click'); await flushPromises()
    const result = w!.find('[data-test=git-execution-result]')
    expect(result.text()).toContain('받아오기 건너뜀')
    expect(result.text()).toContain('원격에 연결하지 못함')
    expect(result.attributes('title')).toContain('git_error · network')
  })
  it('reads the reason of a server run from skippedDetail', async () => {
    const run: GitExecution = { ...newExecution('push', 'v0.2'), jobId: 'job-1', completed: ['commit', 'update', 'merge', 'push'],
      cursor: 4, status: 'complete', skipped: { update: 'git_error' }, skippedDetail: { update: 'timeout' } }
    await setup({ loadExecution: async () => run, startExecution: async () => run }, done())
    const result = w!.find('[data-test=git-execution-result]')
    expect(result.text()).toContain('완료 · 받아오기 건너뜀 · 원격 응답 없음(시간 초과)')
  })
  // A run that passed the update over and then stopped (at 푸시) said only 「푸시에서 멈춤 · …」: the skip showed as a
  // grey chip and nothing else.
  const stoppedAfterSkip = (skipCause: string, error: string, detail: string | null): GitExecution => ({
    ...newExecution('push', 'v0.2'), jobId: 'job-1', completed: ['commit', 'update', 'merge'], cursor: 3, status: 'stopped',
    error, detail, skipped: { update: 'git_error' }, skippedDetail: { update: skipCause } })
  it('says the update was passed over on the stop line too, without repeating the same reason', async () => {
    const run = stoppedAfterSkip('network', 'git_error', 'network')
    await setup({ loadExecution: async () => run, startExecution: async () => run }, done())
    const reason = w!.find('[data-test=git-stop-reason]').text()
    expect(reason).toContain('푸시에서 멈춤 · 받아오기 건너뜀 · 원격에 연결하지 못함 · 네트워크 확인')
    expect(reason.split('원격에 연결하지 못함').length - 1).toBe(1)
  })
  it('names both reasons when the skip and the stop differ', async () => {
    const run = stoppedAfterSkip('timeout', 'push_rejected', null)
    await setup({ loadExecution: async () => run, startExecution: async () => run }, done())
    const reason = w!.find('[data-test=git-stop-reason]').text()
    expect(reason).toContain('푸시에서 멈춤 · 받아오기 건너뜀 · 원격 응답 없음(시간 초과)')
    expect(reason).toContain('푸시 거절됨')
  })
  it('keeps the plain stop line when nothing was passed over', async () => {
    const run: GitExecution = { ...stoppedAfterSkip('network', 'git_error', 'network'), skipped: {}, skippedDetail: {} }
    await setup({ loadExecution: async () => run, startExecution: async () => run }, done())
    const reason = w!.find('[data-test=git-stop-reason]').text()
    expect(reason).toContain('푸시에서 멈춤 · 원격에 연결하지 못함')
    expect(reason).not.toContain('받아오기 건너뜀')
  })
})
