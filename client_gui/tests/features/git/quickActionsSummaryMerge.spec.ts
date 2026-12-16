import { describe, expect, it } from 'vitest'
import type { ManualMergeView } from '@/features/git/types'
import { createGitSourceFake } from '@testkit/seed/features/git/gitSourceFake'
import { mountPanel } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'

// The summary line's merge cell shows one number: the split of commits and merge commits is in the cell tooltip and in the merge row.

async function setup(merge: Partial<ManualMergeView>) {
  const wt = createWorktreeSourceFake({
    status: worktreeStatus({ files: [] }),
    merge: manualMergeView({ workBaseBehind: 0, ...merge }),
    results: mergeResults(),
  })
  const git = createGitSourceFake({}, { worktree: wt.source })
  return mountPanel(git)
}

describe('summary line merge cell shows one number', () => {
  it('commits 1 and merge commits 1 show the commit count only, split in the tooltip', async () => {
    const w = await setup({ aheadOfTarget: 2, aheadCommits: 1, aheadMerges: 1, contentChanges: true })
    const cell = w.findAll('[data-test=git-execution-steps] .st')[2]!
    expect(cell.text().replace(/\s+/g, ' ').trim()).toBe('v0.2 1')
    expect(w.find('[data-test=git-summary-merge-ahead]').text()).toBe('1')
    expect(w.find('[data-test=git-summary-merge-merges]').exists()).toBe(false)
    expect(cell.find('svg').exists()).toBe(false)
    expect(cell.attributes('title')).toBe('커밋 1 · 머지 커밋 1')
    expect(w.find('[data-test=git-worktree-summary-merge]').text()).toBe('1')
    expect(w.find('[data-test=git-worktree-summary-merges]').text()).toBe('1')
  })

  it('merge commits only with content changes show their count as the one number', async () => {
    const w = await setup({ aheadOfTarget: 2, aheadCommits: 0, aheadMerges: 2, contentChanges: true })
    const cell = w.findAll('[data-test=git-execution-steps] .st')[2]!
    expect(cell.text().replace(/\s+/g, ' ').trim()).toBe('v0.2 2')
    expect(w.find('[data-test=git-summary-merge-ahead]').text()).toBe('2')
    expect(cell.attributes('title')).toBe('머지 커밋 2 · 병합하면 v0.2 내용이 바뀜')
  })

  it('merge commits only without content changes show the target alone, dimmed', async () => {
    const w = await setup({ aheadOfTarget: 2, aheadCommits: 0, aheadMerges: 2, contentChanges: false })
    const cell = w.findAll('[data-test=git-execution-steps] .st')[2]!
    expect(cell.text().replace(/\s+/g, ' ').trim()).toBe('v0.2')
    expect(cell.classes()).toContain('skip')
    expect(w.find('[data-test=git-summary-merge-ahead]').exists()).toBe(false)
  })

  it('commits only show no tooltip', async () => {
    const w = await setup({ aheadOfTarget: 3, aheadCommits: 3, aheadMerges: 0, contentChanges: true })
    const cell = w.findAll('[data-test=git-execution-steps] .st')[2]!
    expect(cell.text().replace(/\s+/g, ' ').trim()).toBe('v0.2 3')
    expect(cell.attributes('title')).toBeUndefined()
  })
})
