import { describe, expect, it } from 'vitest'
import type { GitWorktreeSource } from '@/features/git/gitSource'
import { newExecution, type GitExecution } from '@/features/git/gitExecution'
import { createGitSourceFake, gitError, type SourceCall } from '@testkit/seed/features/git/gitSourceFake'
import { mountPanel } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake, type WorktreeFakeState } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { settle } from '@testkit/time/settle'

// The quick execution's feedback: the stop line of a run, the retry, and the line of an individual update.

const count = (fake: { calls: SourceCall[] }, method: string) => fake.calls.filter((call) => call.method === method).length

// A Flow with nothing left to merge or push, so a run that gets past the update finishes.
const done = (): Partial<WorktreeFakeState> => ({
  merge: manualMergeView({ aheadOfTarget: 0 }),
  results: mergeResults({ results: [mergeResultRow()] }),
})

async function setup(extra: Partial<GitWorktreeSource>, seed: Partial<WorktreeFakeState> = {}) {
  const wt = createWorktreeSourceFake({ status: worktreeStatus({ files: [] }), ...seed }, extra)
  const git = createGitSourceFake({}, { worktree: wt.source })
  const wrapper = await mountPanel(git)
  return { wrapper, wt }
}

describe('quick execution feedback', () => {
  it('says in words why a push-scope run stopped at update, with its code and a retry', async () => {
    let failing = true
    const { wrapper: w, wt } = await setup(
      {
        updateFromBase: async () => {
          if (failing) throw gitError(409, 'group_untracked_conflict')
          return { status: 'no_change', mergeId: null } as never
        },
      },
      done(),
    )
    await w.find('[data-test=git-execute]').trigger('click')
    await settle(2)
    expect(w.find('[data-test=git-execution-steps] .st.bad').text()).toBe('받아오기')
    expect(w.find('[data-test=git-stop-reason]').text()).toContain('작업 파일이 받아오기를 막음')
    expect(w.find('[data-test=git-stop-reason]').attributes('title')).toContain('group_untracked_conflict')
    expect(w.find('[data-test=git-fix-files]').text()).toBe('파일 보기')
    failing = false
    await w.find('[data-test=git-retry]').trigger('click')
    await settle(2)
    expect(count(wt, 'updateFromBase')).toBe(2)
    expect(w.find('[data-test=git-stop-reason]').exists()).toBe(false)
  })

  it('passes over an update the server refuses for its own state and says so in one word', async () => {
    for (const code of ['git_error', 'base_dirty', 'group_work_base_unverified']) {
      const { wrapper: w } = await setup({ updateFromBase: async () => { throw gitError(409, code) } }, done())
      await w.find('[data-test=git-execute]').trigger('click')
      await settle(2)
      expect(w.find('[data-test=git-stop-reason]').exists()).toBe(false)
      const result = w.find('[data-test=git-execution-result]')
      expect(result.text()).toContain('받아오기 건너뜀')
      expect(result.attributes('title')).toContain(code)
      w.unmount()
    }
  })

  it('shows the files button as a named icon beside the two text buttons of an uncommitted stop', async () => {
    const run: GitExecution = { ...newExecution('push', 'v0.2'), jobId: 'job-1', completed: ['commit'], cursor: 1, status: 'stopped', error: 'uncommitted_changes' }
    const { wrapper: w } = await setup({ loadExecution: async () => run, startExecution: async () => run }, done())
    const files = w.findAll('[data-test=git-fix-files]')
    expect(files).toHaveLength(1)
    expect(files[0]!.text()).toBe('')
    expect(files[0]!.find('[data-icon=file]').exists()).toBe(true)
    expect([files[0]!.attributes('title'), files[0]!.attributes('aria-label')]).toEqual(['파일 보기', '파일 보기'])
    expect(w.findAll('[data-test=git-stop-actions] .gq-right button').map((b) => b.text())).toEqual(['다시 시도', '커밋하고 계속'])
    await files[0]!.trigger('click')
    expect(w.findComponent({ name: 'GitQuickActions' }).emitted('details')).toEqual([['files']])
  })

  it('shows what an individual update did right in the Git tab', async () => {
    const { wrapper: w } = await setup({ updateFromBase: async () => ({ status: 'no_change', mergeId: null }) } as Partial<GitWorktreeSource>)
    await w.find('[data-test=git-action-update]').trigger('click')
    await settle(2)
    expect(w.find('[data-test=git-quick-notice-apply]').text()).toContain('이미 최신')
    expect(w.find('[data-test=git-quick-notice-apply]').classes()).toContain('is-ok')
  })

  it('shows an individual update refusal as a reason, not a bare failure', async () => {
    const { wrapper: w } = await setup({ updateFromBase: async () => { throw gitError(409, 'base_dirty') } })
    await w.find('[data-test=git-action-update]').trigger('click')
    await settle(2)
    const line = w.find('[data-test=git-quick-notice-apply]')
    expect(line.text()).toContain('베이스에 커밋 안 한 수정 파일')
    expect(line.text()).toContain('base_dirty')
    expect(line.classes()).toContain('is-error')
  })
})
