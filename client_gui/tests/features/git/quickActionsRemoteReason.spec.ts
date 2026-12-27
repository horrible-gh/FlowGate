import { describe, expect, it } from 'vitest'
import type { GitWorktreeSource } from '@/features/git/gitSource'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import type { WorktreeFakeState } from '@testkit/seed/features/git/worktreeSourceFake'
import { createGitSourceFake } from '@testkit/seed/features/git/gitSourceFake'
import { mountPanel } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { settle } from '@testkit/time/settle'

// Every remote git command is retried on the server; when the fetch of the update step still fails, the screen names why,
// on the individual action's line and on a run that passed the update step over.

// An error the way axios hands over a failed fetch, with the server's cause in the details.
function fetchFailed(cause: string | null): Error {
  return Object.assign(new Error('git_error'), {
    isAxiosError: true,
    response: {
      status: 500,
      data: {
        ok: false,
        error: {
          code: 'git_error',
          message: 'server text never shown',
          details: cause ? { stage: 'fetch', cause } : {},
        },
      },
    },
  })
}

const done = (): Partial<WorktreeFakeState> => ({
  merge: manualMergeView({ aheadOfTarget: 0 }),
  results: mergeResults({ results: [mergeResultRow()] }),
})

async function setup(extra: Partial<GitWorktreeSource>, seed: Partial<WorktreeFakeState> = {}) {
  const wt = createWorktreeSourceFake({ status: worktreeStatus({ files: [] }), ...seed }, extra)
  const git = createGitSourceFake({}, { worktree: wt.source })
  return mountPanel(git)
}

const failing = (cause: string | null): Partial<GitWorktreeSource> => ({
  updateFromBase: async () => {
    throw fetchFailed(cause)
  },
})

// A run that passed the update over and then stopped at push.
const stoppedAfterSkip = (skipCause: string, error: string, detail: string | null): GitExecution => ({
  ...newExecution('push', 'v0.2'),
  jobId: 'job-1',
  completed: ['commit', 'update', 'merge'],
  cursor: 3,
  status: 'stopped',
  error,
  detail,
  skipped: { update: 'git_error' },
  skippedDetail: { update: skipCause },
})

const updateStep = (w: Awaited<ReturnType<typeof setup>>) => w.findAll('[data-test=git-execution-steps] .st')[1]!

describe('remote failure reason', () => {
  it('names the cause of an individual update that failed after the retries', async () => {
    const w = await setup(failing('network'))
    await w.find('[data-test=git-action-update]').trigger('click')
    await settle(2)
    const line = w.find('[data-test=git-quick-notice-apply]')
    expect(line.text()).toContain('원격에 연결하지 못함')
    expect(line.text()).not.toContain('인증 정보나 네트워크 확인')
    expect(line.text()).toContain('git_error')
    expect(line.classes()).toContain('is-error')
  })

  it('names a timeout and an auth failure the same way', async () => {
    for (const [cause, words] of [['timeout', '원격 응답 없음(시간 초과)'], ['auth', '원격 인증 실패']] as const) {
      const w = await setup(failing(cause))
      await w.find('[data-test=git-action-update]').trigger('click')
      await settle(2)
      expect(w.find('[data-test=git-quick-notice-apply]').text()).toContain(words)
      w.unmount()
    }
  })

  it('keeps the generic wording when the server gave no known cause', async () => {
    for (const cause of ['unknown', null]) {
      const w = await setup(failing(cause))
      await w.find('[data-test=git-action-update]').trigger('click')
      await settle(2)
      expect(w.find('[data-test=git-quick-notice-apply]').text()).toContain('원격에서 받지 못함')
      w.unmount()
    }
  })

  it('says on the result line that a run passed the update step over, and why on hover', async () => {
    const w = await setup(failing('network'), done())
    await w.find('[data-test=git-execute]').trigger('click')
    await settle(2)
    const result = w.find('[data-test=git-execution-result]')
    expect(result.text()).toContain('받아오기 건너뜀')
    expect(result.text()).not.toContain('원격에 연결하지 못함')
    expect(result.attributes('title')).toContain('원격에 연결하지 못함')
    expect(result.attributes('title')).toContain('git_error · network')
  })

  it('reads the reason of a server run from skippedDetail', async () => {
    const run: GitExecution = {
      ...newExecution('push', 'v0.2'),
      jobId: 'job-1',
      completed: ['commit', 'update', 'merge', 'push'],
      cursor: 4,
      status: 'complete',
      skipped: { update: 'git_error' },
      skippedDetail: { update: 'timeout' },
    }
    const w = await setup({ loadExecution: async () => run, startExecution: async () => run }, done())
    const result = w.find('[data-test=git-execution-result]')
    expect(result.text()).toBe('받아오기 건너뜀')
    expect(result.classes()).toContain('left')
    expect(result.attributes('title')).toContain('받아오기 건너뜀 · 원격 응답 없음(시간 초과)')
  })

  it('leaves the cause to the hover when changes remain after the run too', async () => {
    const run: GitExecution = {
      ...newExecution('push', 'v0.2'),
      jobId: 'job-1',
      completed: ['commit', 'update', 'merge', 'push'],
      cursor: 4,
      status: 'remaining',
      skipped: { update: 'git_error' },
      skippedDetail: { update: 'auth' },
    }
    const w = await setup({ loadExecution: async () => run, startExecution: async () => run }, done())
    const result = w.find('[data-test=git-execution-result]')
    expect(result.text()).toBe('완료 · 남은 변경 있음 · 받아오기 건너뜀')
    expect(result.attributes('title')).toContain('원격 인증 실패')
  })

  it('says on the update step that it was passed over, and on the stop line the stop reason alone', async () => {
    const run = stoppedAfterSkip('network', 'git_error', 'network')
    const w = await setup({ loadExecution: async () => run, startExecution: async () => run }, done())
    expect(w.find('[data-test=git-stop-reason]').text()).toBe('원격에 연결하지 못함')
    expect(updateStep(w).attributes('title')).toContain('받아오기 건너뜀 · 원격에 연결하지 못함')
  })

  it('names both reasons when the skip and the stop differ', async () => {
    const run = stoppedAfterSkip('timeout', 'push_rejected', null)
    const w = await setup({ loadExecution: async () => run, startExecution: async () => run }, done())
    expect(w.find('[data-test=git-stop-reason]').text()).toBe('푸시 거절됨')
    expect(updateStep(w).attributes('title')).toContain('받아오기 건너뜀 · 원격 응답 없음(시간 초과)')
  })

  it('keeps the plain stop line when nothing was passed over', async () => {
    const run: GitExecution = { ...stoppedAfterSkip('network', 'git_error', 'network'), skipped: {}, skippedDetail: {} }
    const w = await setup({ loadExecution: async () => run, startExecution: async () => run }, done())
    expect(w.find('[data-test=git-stop-reason]').text()).toBe('원격에 연결하지 못함')
    expect(updateStep(w).attributes('title')).toBeUndefined()
  })
})
