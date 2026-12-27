import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import type { GitResolverAttempt } from '@/features/git/types'
import { conflictSession, createGitSourceFake, gitStatus, pendingRow, type SourceCall } from '@testkit/seed/features/git/gitSourceFake'
import { mountPanel } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The run box while a run waits on a conflict session: the waiting line, the conflict card and the AI resolution state.

const count = (fake: { calls: SourceCall[] }, method: string) => fake.calls.filter((call) => call.method === method).length

const run = (overrides: Partial<GitExecution>): GitExecution => ({
  ...newExecution('push', 'v0.2'),
  jobId: 'job-1',
  completed: ['commit'],
  cursor: 1,
  ...overrides,
})

async function setup(execution: GitExecution, conflictRow: boolean, attempt: GitResolverAttempt | null = null) {
  const wt = createWorktreeSourceFake(
    {
      status: worktreeStatus({ files: [] }),
      merge: manualMergeView({ aheadOfTarget: 0 }),
      results: mergeResults({ results: [mergeResultRow()] }),
    },
    { loadExecution: async () => execution, startExecution: async () => execution },
  )
  const git = createGitSourceFake(
    {
      status: gitStatus({ pending: conflictRow ? [pendingRow()] : [] }),
      conflicts: { ...conflictSession(), resolverAttempt: attempt },
    },
    { worktree: wt.source },
  )
  const wrapper = await mountPanel(git)
  return { wrapper, git, wt }
}

describe('a run waiting on a conflict session', () => {
  it('says the run waits on the conflict and shows its conflict card once, never as a stop', async () => {
    const { wrapper: w } = await setup(run({ status: 'running', mergeId: 7 }), true)
    const waiting = w.find('[data-test=git-execution-waiting]')
    expect(waiting.exists()).toBe(true)
    expect(waiting.text()).toContain('받아오기 충돌')
    expect(w.text()).not.toContain('받아오기에서 멈춤')
    expect(w.findAll('[data-test=git-conflict-card]')).toHaveLength(1)
    expect(w.find('[data-test=git-quick-actions] [data-test=git-conflict-card]').exists()).toBe(true)
  })

  it('polls the execution and the status again while the conflict card is not shown yet', async () => {
    const clock = fakeClock()
    const { git, wt } = await setup(run({ status: 'running', mergeId: 7 }), false)
    const before = count(git, 'loadStatus')
    await clock.advance(2600)
    await settle(2)
    expect(count(wt, 'loadExecution')).toBeGreaterThan(1)
    expect(count(git, 'loadStatus')).toBeGreaterThan(before)
  })

  it('says the AI is resolving, concisely', async () => {
    const { wrapper: w } = await setup(run({ status: 'running', mergeId: 7, conflictAi: { state: 'running' } }), true)
    const waiting = w.find('[data-test=git-execution-waiting]')
    expect(waiting.attributes('data-ai')).toBe('running')
    expect(waiting.text()).toContain('AI 해결 중')
  })

  it('names a failed AI resolution with its lost lines on hover instead of waiting silently', async () => {
    const failed = run({
      status: 'running',
      mergeId: 7,
      conflictAi: { state: 'failed', code: 'conflict_supersede_invalid', path: 'a.py', lines: ['logger.info(1)'], lineCount: 2 },
    })
    const { wrapper: w } = await setup(failed, true)
    const waiting = w.find('[data-test=git-execution-waiting]')
    expect(waiting.attributes('data-ai')).toBe('failed')
    expect(waiting.text()).toContain('받아오기 충돌 · AI 해결 실패 · 빠진 줄 2개')
    expect(waiting.find('.why').attributes('title')).toContain('logger.info(1)')
    expect(w.find('[data-test=git-conflict-manual]').text()).toBe('직접 해결')
    expect(w.find('[data-test=git-conflict-abort]').text()).toBe('중단')
  })

  it('the conflict card keeps the failed AI attempt of the server record: reason, file, lost lines, what to do next', async () => {
    const attempt: GitResolverAttempt = {
      runId: 'r1',
      state: 'failed',
      code: 'conflict_side_dropped',
      path: 'server/a.py',
      lines: ['logger.info(1)'],
      lineCount: 1,
      provider: 'opus',
    }
    const { wrapper: w } = await setup(
      run({ status: 'running', mergeId: 7, conflictAi: { state: 'failed', code: 'conflict_side_dropped' } }),
      true,
      attempt,
    )
    const failed = w.find('[data-test=git-conflict-ai-failed]')
    expect(failed.exists()).toBe(true)
    expect(failed.text()).toContain('AI 해결 실패 · 한쪽 변경이 빠짐')
    expect(failed.text()).toContain('server/a.py')
    expect(failed.text()).toContain('logger.info(1)')
    expect(failed.text()).toContain('다른 AI로 다시 하거나 직접 해결하세요.')
    expect(w.find('[data-test=git-conflict-ai]').text()).toContain('다른 AI로')
  })

  // A user stop leaves the regular [AI 해결] action available and shows a single muted line.
  it('an AI run the person stopped reads as stopped, in the run box and on the card, not as a failure', async () => {
    const stopped = { runId: 'r1', state: 'failed', code: 'cancelled', path: null, lines: [], lineCount: 0, provider: 'opus' } as const
    const { wrapper: w } = await setup(run({ status: 'running', mergeId: 7, conflictAi: { state: 'failed', code: 'cancelled' } }), true, stopped)
    expect(w.find('[data-test=git-execution-waiting]').text()).toBe('받아오기 충돌 · AI 해결 중지됨')
    const card = w.find('[data-test=git-conflict-ai-stopped]')
    expect(card.text()).toBe('AI 해결 중지됨')
    expect(card.attributes('role')).toBeUndefined()
    expect(w.find('[data-test=git-conflict-ai-failed]').exists()).toBe(false)
    expect(w.find('[role=alert]').exists()).toBe(false)
    expect(w.text()).not.toContain('다른 AI로 다시 하거나 직접 해결하세요.')
    const ai = w.find('[data-test=git-conflict-ai]')
    expect(ai.text()).toBe('✦ AI 해결 ▾')
    expect(ai.attributes('title')).toBe('AI 해결')
    expect(ai.attributes('aria-label')).toBe('AI 해결')
    expect(w.find('[data-test=git-conflict-ai-outcome]').exists()).toBe(false)
  })

  it('a stopped AI run reads as stopped in en and ja too', async () => {
    const stopped: GitResolverAttempt = { runId: 'r1', state: 'failed', code: 'cancelled', path: null, lines: [], lineCount: 0, provider: 'opus' }
    const { wrapper: w } = await setup(run({ status: 'running', mergeId: 7, conflictAi: { state: 'failed', code: 'cancelled' } }), true, stopped)
    try {
      i18n.global.locale.value = 'en'
      await settle()
      expect(w.find('[data-test=git-execution-waiting]').text()).toContain('conflict · AI resolve stopped')
      expect(w.find('[data-test=git-conflict-ai-stopped]').text()).toBe('AI resolve stopped')
      i18n.global.locale.value = 'ja'
      await settle()
      expect(w.find('[data-test=git-execution-waiting]').text()).toContain('競合 · AI 解決を停止')
      expect(w.find('[data-test=git-conflict-ai-stopped]').text()).toBe('AI 解決を停止')
    } finally {
      i18n.global.locale.value = 'ko'
    }
  })

  it('a refusal whose run is still working is not shown as a failure', async () => {
    const refused: GitResolverAttempt = { runId: 'r1', state: 'rejected', code: 'conflict_side_dropped', path: 'a.py', lines: [], lineCount: 0, provider: null }
    const { wrapper: w } = await setup(run({ status: 'running', mergeId: 7 }), true, refused)
    expect(w.find('[data-test=git-conflict-ai-failed]').exists()).toBe(false)
    expect(w.find('[data-test=git-conflict-ai]').text()).toContain('AI 해결')
  })

  it('says it is checking while no card is shown yet, never closed or stopped', async () => {
    const { wrapper: w } = await setup(run({ status: 'running', mergeId: 7 }), false)
    expect(w.find('[data-test=git-execution-waiting]').text()).toContain('받아오기 충돌 · 상태 확인 중')
    expect(w.text()).not.toContain('세션 닫힘')
    expect(w.text()).not.toContain('받아오기에서 멈춤')
    expect(w.find('[data-test=git-conflict-card]').exists()).toBe(false)
  })

  it('names an aborted conflict session as the stop reason', async () => {
    const { wrapper: w } = await setup(run({ status: 'stopped', error: 'merge_aborted' }), false)
    const reason = w.find('[data-test=git-stop-reason]')
    expect(reason.text()).toBe('충돌 세션 중단됨')
    expect(w.find('[data-test=git-execution-steps] .st.bad').text()).toBe('받아오기')
    expect(reason.text()).not.toContain('알 수 없는 이유')
  })

  it('a finished run leaves a later conflict card to the exception list, still exactly once', async () => {
    const done = run({ status: 'complete', completed: ['commit', 'update', 'merge', 'push'], cursor: 4 })
    const { wrapper: w } = await setup(done, true)
    expect(w.findAll('[data-test=git-conflict-card]')).toHaveLength(1)
    expect(w.find('[data-test=git-quick-actions] [data-test=git-conflict-card]').exists()).toBe(false)
  })
})
