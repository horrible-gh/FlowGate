import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { DesignerGitPanel } from '@/features/git'
import { apiFake } from '@testkit/network/apiFake'
import { doubleClick, isShown, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell, selectRightTab } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { GIT_FLOW_ID, RELEASE_FILE, WORKTREE_FILE, serveShellGitDiff } from '@testkit/seed/features/git/shellGitDiffReplies'
import { settle } from '@testkit/time/settle'

const find = (test: string) => document.body.querySelector<HTMLElement>(`[data-test="${test}"]`)
const GROUPS = '/api/v1/projects/p/git/groups/'
const GROUP = `/api/v1/projects/p/git/groups/${GIT_FLOW_ID}`
const readsOf = (suffix: string) =>
  apiFake.requests.filter((request) => request.method === 'GET' && request.path.startsWith(GROUPS) && request.path.endsWith(`/${suffix}`))
const diffReads = () => readsOf('diff').map((request) => [request.path, request.query])

beforeEach(() => {
  prepareShell()
})

async function openFlow(wrapper: VueWrapper, label: string) {
  const shown = wrapper.findAll('[data-explorer-row]').some((row) => row.find('[data-test="project-explorer-label"]').text() === label)
  if (!shown) await doubleClick(wrapper, 'UI 개선')
  await doubleClick(wrapper, label)
}

// The Git tab's entries open the Git modeless on their tab; its top tabs switch.
async function openGitWindow(tab: string) {
  const selector = `[data-test="git-worktree-entry"][data-tab="${tab}"], [data-test="git-window-tab"][data-tab="${tab}"]`
  // Only the footer `Diff` entry opens the window; its top tabs reach the others.
  if (!document.body.querySelector(selector)) {
    document.body.querySelector<HTMLElement>('[data-test="git-worktree-entry"][data-tab="diff"]')!.click()
    await settle(8)
  }
  document.body.querySelector<HTMLElement>(selector)!.click()
  await settle(8)
}

async function openFileDiff(wrapper: VueWrapper) {
  await selectRightTab(wrapper, 'Git')
  await openGitWindow('files')
  find('git-row-open')!.click()
  await settle(8)
}

async function chooseTarget(name: string) {
  await openGitWindow('merge')
  const select = find('git-apply-target') as HTMLSelectElement
  select.value = name
  select.dispatchEvent(new Event('change'))
  await settle(8)
}

// The diff is the detail of the Git modeless `Diff` tab; the Center stays the Flow's.
const inGitWindow = (element: HTMLElement | null) => !!element && !!find('git-window')?.contains(element)
function expectCenterUntouched(canvas: HTMLElement | null) {
  const column = find('designer-center-column')
  expect(column).not.toBeNull()
  expect(isShown(column!)).toBe(true)
  expect(find('designer-canvas')).toBe(canvas)
  expect(find('designer-workspace')!.querySelector('[data-test="git-center-diff"]')).toBeNull()
}

describe('Git diff in the Designer shell', () => {
  it('opens the group diff of a changed-file row in the Diff tab and keeps the Flow tabs and Canvas on screen', async () => {
    serveShellGitDiff()
    const wrapper = await mountDesignerShell()
    await openFlow(wrapper, 'Designer v0.2')
    const canvas = find('designer-canvas')
    expect(canvas).not.toBeNull()
    await openFileDiff(wrapper)
    expect(diffReads()).toEqual([[`${GROUP}/diff`, { path: WORKTREE_FILE }]])
    const view = find('git-center-diff')
    expect(inGitWindow(view)).toBe(true)
    expect(find('git-window')!.dataset.tab).toBe('diff')
    expect(find('git-center-diff-path')!.textContent).toBe(WORKTREE_FILE)
    expect(find('git-center-diff-compare')!.textContent).toBe('작업 기준(v0.2) ↔ 작업 파일')
    const kinds = [...document.body.querySelectorAll<HTMLElement>('.gw-diff-line')].map((line) => line.dataset.kind)
    expect(kinds).toEqual(['del', 'add', 'context'])
    expectCenterUntouched(canvas)
    // Nothing goes up to the Shell.
    expect(wrapper.findComponent(DesignerGitPanel).emitted('open-diff')).toBeUndefined()
    expect(wrapper.findComponent(DesignerGitPanel).emitted('git-center-diff-refresh')).toBeUndefined()
    // The back-to-list button returns to the file management tab, where the file was opened.
    find('git-center-diff-back')!.click()
    await settle(8)
    expect(find('git-center-diff')).toBeNull()
    expect(find('git-window')!.dataset.tab).toBe('files')
    expect(find('git-row-open')).not.toBeNull()
  })

  it('opens the diff against the target from a Diff list row, goes back to the list, and closes it when the target changes', async () => {
    serveShellGitDiff()
    const wrapper = await mountDesignerShell()
    await openFlow(wrapper, 'Designer v0.2')
    const canvas = find('designer-canvas')
    await selectRightTab(wrapper, 'Git')
    await chooseTarget('release')
    await openGitWindow('diff')
    expect(readsOf('changes').at(-1)).toMatchObject({ path: `${GROUP}/changes`, query: { base: 'release' } })
    find('git-apply-diff-row')!.click()
    await settle(8)
    expect(diffReads()).toEqual([[`${GROUP}/diff`, { path: RELEASE_FILE, base: 'release' }]])
    expect(find('git-center-diff-compare')!.textContent).toBe('release 기준 ↔ 작업 파일')
    expect(inGitWindow(find('git-center-diff'))).toBe(true)
    expectCenterUntouched(canvas)
    find('git-center-diff-back')!.click()
    await settle(8)
    expect(find('git-window')!.dataset.tab).toBe('diff')
    expect(find('git-apply-diff-row')!.dataset.path).toBe(RELEASE_FILE)
    // Open it again, then go back to the default target: the comparison diff closes.
    find('git-apply-diff-row')!.click()
    await settle(8)
    await chooseTarget('v0.2')
    await openGitWindow('diff')
    expect(find('git-center-diff')).toBeNull()
    expect(find('git-apply-diff-empty')).not.toBeNull()
  })

  it('keeps a worktree file diff open when the merge target changes', async () => {
    serveShellGitDiff()
    const wrapper = await mountDesignerShell()
    await openFlow(wrapper, 'Designer v0.2')
    await openFileDiff(wrapper)
    await chooseTarget('release')
    await openGitWindow('diff')
    expect(find('git-center-diff')).not.toBeNull()
    expect(find('git-center-diff-compare')!.textContent).toBe('작업 기준(v0.2) ↔ 작업 파일')
  })

  it('closes the diff with the Git modeless and shows the Diff list first when it is opened again', async () => {
    serveShellGitDiff()
    const wrapper = await mountDesignerShell()
    await openFlow(wrapper, 'Designer v0.2')
    await openFileDiff(wrapper)
    const windowPanel = find('git-window')!.closest<HTMLElement>('.ui-modeless-panel')!
    windowPanel.querySelector<HTMLElement>('button[data-modeless-action="close"]')!.click()
    await settle(8)
    expect(find('git-window')).toBeNull()
    await openGitWindow('diff')
    expect(find('git-center-diff')).toBeNull()
    expect(find('git-apply-info')).not.toBeNull()
  })

  it('closes the window and the diff when another Flow is opened', async () => {
    serveShellGitDiff()
    const wrapper = await mountDesignerShell()
    await openFlow(wrapper, 'Designer v0.2')
    await openFileDiff(wrapper)
    expect(find('git-center-diff')).not.toBeNull()
    await openFlow(wrapper, 'Canvas')
    expect(find('git-center-diff')).toBeNull()
    expect(find('git-window')).toBeNull()
    expect(isShown(find('designer-center-column')!)).toBe(true)
    expect(find('designer-canvas')?.getAttribute('data-flow-id')).toBe('p.ui.0002')
  })

  // A conflict file opens the Git part's own direct resolver, not the Center diff.
  it('opens the conflict resolver and no diff for a conflict file', async () => {
    serveShellGitDiff({ pending: [{ group_id: GIT_FLOW_ID, status: 'conflict', merge_id: 7, ac_doc_id: null, review_state: null, final_approval_bound: false }] })
    const wrapper = await mountDesignerShell()
    await openFlow(wrapper, 'Designer v0.2')
    await selectRightTab(wrapper, 'Git')
    const file = document.body.querySelector<HTMLElement>('[data-test="git-conflict-card"] .gx-file')
    expect(file).not.toBeNull()
    file!.click()
    await settle(8)
    expect(wrapper.findComponent(DesignerGitPanel).emitted('open-diff')).toBeUndefined()
    expect(find('git-conflict-window')).not.toBeNull()
    expect(find('git-center-diff')).toBeNull()
    expect(diffReads()).toEqual([])
    expect(isShown(find('designer-center-column')!)).toBe(true)
  })
})
