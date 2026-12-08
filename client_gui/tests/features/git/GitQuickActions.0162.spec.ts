import { afterEach, describe, it, expect } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { DesignerGitPanel } from '@/features/git'
import type { ManualMergeView } from '@/features/git/types'
import { createFakeGitSource, G, P } from './fakeGitSource'
import { createFakeWorktreeSource, worktreeStatus, manualMergeView, mergeResults } from './fakeWorktreeSource'
registerAppMessages(i18n)
let w: VueWrapper | null = null
afterEach(() => { w?.unmount(); document.body.innerHTML = ''; w = null })
// flowgate.v02test.0162: the summary line's merge cell is 「branch + one number」; the merge-commit icon and its
// second number are gone from it, the split is in the cell's tooltip and in the 병합 row.
async function setup(merge: Partial<ManualMergeView>) {
  i18n.global.locale.value = 'ko'
  const wt = createFakeWorktreeSource({ status: worktreeStatus({ files: [] }), merge: manualMergeView({ workBaseBehind: 0, ...merge }), results: mergeResults() })
  const fake = createFakeGitSource({}, { worktree: wt.source })
  w = mount(DesignerGitPanel, { props: { projectId: P, flow: { groupId: G, name: 'Flow' }, source: fake.source, readOnly: false }, attachTo: document.body, global: { plugins: [i18n] } })
  await flushPromises()
}
const cell = () => w!.findAll('[data-test=git-execution-steps] .st')[2]
const text = () => cell().text().replace(/\s+/g, ' ').trim()
describe('F162 summary line merge cell shows one number', () => {
  it('commits 1 + merge commits 1 → the commit count only, split in the tooltip', async () => {
    await setup({ aheadOfTarget: 2, aheadCommits: 1, aheadMerges: 1, contentChanges: true })
    expect(text()).toBe('v0.2 1')
    expect(w!.find('[data-test=git-summary-merge-ahead]').text()).toBe('1')
    expect(w!.find('[data-test=git-summary-merge-merges]').exists()).toBe(false)
    expect(cell().find('svg').exists()).toBe(false)
    expect(cell().attributes('title')).toBe('커밋 1 · 머지 커밋 1')
    expect(w!.find('[data-test=git-worktree-summary-merge]').text()).toBe('1')
    expect(w!.find('[data-test=git-worktree-summary-merges]').text()).toBe('1')
  })
  it('merge commits only, content changes → their count as the one number', async () => {
    await setup({ aheadOfTarget: 2, aheadCommits: 0, aheadMerges: 2, contentChanges: true })
    expect(text()).toBe('v0.2 2')
    expect(w!.find('[data-test=git-summary-merge-ahead]').text()).toBe('2')
    expect(cell().attributes('title')).toBe('머지 커밋 2 · 병합하면 v0.2 내용이 바뀜')
  })
  it('merge commits only, content unchanged → nothing to merge', async () => {
    await setup({ aheadOfTarget: 2, aheadCommits: 0, aheadMerges: 2, contentChanges: false })
    expect(text()).toBe('v0.2 병합할 것 없음')
    expect(w!.find('[data-test=git-summary-merge-ahead]').exists()).toBe(false)
  })
  it('commits only → no tooltip', async () => {
    await setup({ aheadOfTarget: 3, aheadCommits: 3, aheadMerges: 0, contentChanges: true })
    expect(text()).toBe('v0.2 3')
    expect(cell().attributes('title')).toBeUndefined()
  })
})
