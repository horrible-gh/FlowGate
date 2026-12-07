// flowgate.v02test.0161 — the [로컬 병합 되돌리기] preview and its done line stay on screen across the execution poll.
// The poll reads git/execution every 2.5s and stores a fresh object each time; the reset watch compared a getter's new
// array by identity, so both closed on the first poll after they opened (test server 1, 90c6e6a, case 10).
import { afterEach, describe, it, expect, vi } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { DesignerGitPanel } from '@/features/git'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import type { MergeRollbackView } from '@/features/git/types'
import { createFakeGitSource, G, P } from './fakeGitSource'
import { createFakeWorktreeSource, worktreeStatus, manualMergeView, mergeResults, mergeResultRow } from './fakeWorktreeSource'
registerAppMessages(i18n)
let w: VueWrapper | null = null
afterEach(() => { w?.unmount(); document.body.innerHTML = ''; w = null; vi.useRealTimers() })

// A new object on every read, as the server's JSON is.
const rejected = (): GitExecution => ({
  ...newExecution('push', 'v0.2'), jobId: 'job-1', status: 'stopped', completed: ['commit', 'update', 'merge'], cursor: 3,
  error: 'push_rejected', pushReject: { kind: 'protected_branch', lines: ['remote: protected branch'], links: [] },
})
const view = (): MergeRollbackView => ({
  targetBranch: 'v0.2', available: true, reason: null, localTip: 'abc1234def567',
  commits: [{ sha: 'abc1234def567', subject: 'Merge Flow', merge: true, groupId: G, commitCount: 2 }],
  commitsTruncated: false, aheadCount: 3, otherFlows: [],
})

async function setup() {
  vi.useFakeTimers()
  i18n.global.locale.value = 'ko'
  const loadExecution = vi.fn(async () => rejected())
  const rollbackMerge = vi.fn(async () => ({ targetBranch: 'v0.2', removedCount: 3 }))
  const wt = createFakeWorktreeSource({
    status: worktreeStatus({ files: [] }),
    merge: manualMergeView({ aheadOfTarget: 0 }),
    results: mergeResults({ results: [mergeResultRow()] }),
  }, { loadExecution, loadMergeRollback: vi.fn(async () => view()), rollbackMerge })
  const fake = createFakeGitSource({}, { worktree: wt.source })
  w = mount(DesignerGitPanel, { props: { projectId: P, flow: { groupId: G, name: 'Flow' }, source: fake.source, readOnly: false }, attachTo: document.body, global: { plugins: [i18n] } })
  await flushPromises()
  return { loadExecution, rollbackMerge }
}
async function poll(loadExecution: ReturnType<typeof vi.fn>) {
  const before = loadExecution.mock.calls.length
  await vi.advanceTimersByTimeAsync(2600)
  await flushPromises()
  expect(loadExecution.mock.calls.length).toBeGreaterThan(before)
}

describe('0161 local merge rollback across the execution poll', () => {
  it('keeps the preview open through polls, then keeps the done line through polls', async () => {
    const { loadExecution, rollbackMerge } = await setup()
    await w!.find('[data-test=git-reject-rollback]').trigger('click'); await flushPromises()
    expect(w!.find('[data-test=git-rollback]').attributes('data-phase')).toBe('ask')
    await poll(loadExecution)
    await poll(loadExecution)
    expect(w!.find('[data-test=git-rollback]').attributes('data-phase')).toBe('ask')
    expect(w!.find('[data-test=git-rollback-commits]').text()).toContain('abc1234')

    await w!.find('[data-test=git-rollback-confirm]').trigger('click'); await flushPromises()
    expect(rollbackMerge).toHaveBeenCalledWith(G, 'v0.2', 'abc1234def567')
    expect(w!.find('[data-test=git-rollback]').attributes('data-phase')).toBe('done')
    await poll(loadExecution)
    await poll(loadExecution)
    expect(w!.find('[data-test=git-rollback-done]').text()).toContain('v0.2')
    // The reject bar's rollback and retry buttons stay hidden after the rollback, as before the first poll.
    expect(w!.find('[data-test=git-reject-rollback]').exists()).toBe(false)
    expect(w!.find('[data-test=git-retry]').exists()).toBe(false)
  })
})
