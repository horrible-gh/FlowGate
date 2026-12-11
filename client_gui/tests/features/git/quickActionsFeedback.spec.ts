import { describe, expect, it } from 'vitest'
import type { GitWorktreeSource } from '@/features/git/gitSource'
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
    const result = w.find('[data-test=git-execution-result]')
    expect(result.text()).toContain('받아오기에서 멈춤')
    expect(w.find('[data-test=git-stop-reason]').text()).toContain('작업 파일이 받아오기를 막음')
    expect(w.find('[data-test=git-stop-reason]').attributes('title')).toContain('group_untracked_conflict')
    expect(w.find('[data-test=git-fix-files]').exists()).toBe(true)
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
