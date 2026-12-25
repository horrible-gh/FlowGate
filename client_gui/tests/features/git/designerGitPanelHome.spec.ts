import { viewportSize } from '@testkit/browser/viewportSize'
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import type { WorktreeStatus } from '@/features/git/types'
import { click, q, qa, text, typeInto } from '@testkit/seed/features/git/gitPanelScreen'
import { createGitSourceFake } from '@testkit/seed/features/git/gitSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, noDetails, worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import {
  clickEl,
  countWorktree,
  mountWorktree,
  openGitWindowTab,
  staged,
  type WorktreeSetup,
} from '@testkit/seed/features/git/worktreePanelScreen'
import { createWorktreeSourceFake, type WorktreeFakeState } from '@testkit/seed/features/git/worktreeSourceFake'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

const VIEWPORT = { width: window.innerWidth, height: window.innerHeight }

function setViewport(width: number, height: number) {
  viewportSize(width, height)
  window.dispatchEvent(new Event('resize'))
}

afterEach(() => {
  setViewport(VIEWPORT.width, VIEWPORT.height)
})

function setup(init: Partial<WorktreeFakeState> = {}): WorktreeSetup {
  const wt = createWorktreeSourceFake(init)
  const fake = createGitSourceFake({}, { worktree: wt.source })
  return { wt, fake }
}

const entries = () => qa('[data-test="git-worktree-entry"]')
const windowTab = (tab: string) => document.body.querySelector<HTMLElement>(`[data-test="git-window-tab"][data-tab="${tab}"]`)
const panel = (tab: string) => document.body.querySelector<HTMLElement>(`[data-test="git-window-panel"][data-tab="${tab}"]`)
const shown = (el: HTMLElement | null) => !!el && el.style.display !== 'none'
const shell = () => q('git-window')?.closest<HTMLElement>('.ui-modeless-panel') ?? null
const otherShell = () => qa('.ui-modeless-panel').find((p) => !p.contains(q('git-window'))) ?? null
const z = (el: HTMLElement | null) => Number(el?.style.zIndex ?? NaN)
const box = (el: HTMLElement) => {
  const [left, top, width, height] = [el.style.left, el.style.top, el.style.width, el.style.height].map((v) => parseFloat(v))
  return { left, top, width, height, right: left + width, bottom: top + height }
}
const disabled = (sel: string) => q<HTMLButtonElement>(sel)?.disabled
const reads = (t: WorktreeSetup) => ['loadStatus', 'loadManualMerge', 'loadMergeResults'].map((method) => countWorktree(t.wt, method))
const closeButton = () => shell()!.querySelector<HTMLElement>('button[data-modeless-action="close"]')!
const minimizeButton = () => shell()!.querySelector<HTMLElement>('button[data-modeless-action="minimize"]')!
const restoreButton = () => shell()!.querySelector<HTMLElement>('button[data-modeless-action="restore"]')!

async function pressOther() {
  otherShell()!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
  await settle()
}

describe('Git tab home', () => {
  it('scope execution, collapsed individual actions and detailed windows with real counts', async () => {
    const files = [worktreeFile('src/a.ts'), worktreeFile('src/b.ts'), staged('src/c.ts')]
    const t = setup({ status: worktreeStatus({ files }), merge: manualMergeView({ aheadOfTarget: 4 }) })
    await mountWorktree(t, {}, { window: false })
    expect([text('git-worktree-summary-changed'), text('git-worktree-summary-merge')]).toEqual(['3', '4'])
    // The footer keeps the Git station and the `Diff` entry only.
    expect(entries().map((e) => e.dataset.tab)).toEqual(['diff'])
    expect(q('git-open-station')).not.toBeNull()
    expect(q('git-quick-actions')).not.toBeNull()
    expect(text('git-execute')).toBe('실행')
    expect(q('git-individual-rows')!.style.display).toBe('none')
    for (const e of entries()) expect(e.getAttribute('aria-label')).toBeTruthy()
    // No list, commit line, merge target, Diff body or detailed state in the tab.
    for (const sel of ['git-changes', 'git-commit-bar', 'git-apply', 'git-apply-info', 'git-status', 'git-window']) expect(q(sel), sel).toBeNull()
    expect(q('git-worktree')!.querySelector('input, select')).not.toBeNull()
  })

  it('opens the Git station window for a request that came with the panel, and says when it opens and closes', async () => {
    apiFake.on('GET /api/v1/projects/p/git/branches', apiFake.ok({ branches: [] }))
    apiFake.on('GET /api/v1/projects/p/git/config', apiFake.ok({ ok: true, configured: false, config: null }))
    apiFake.on('GET /api/v1/projects/p/git/history', apiFake.ok({ ok: true, base: { branch: 'main', tip: null }, refs: [], flows: [], commits: [], next_cursor: null }))
    const wrapper = await mountWorktree(setup(), { stationRequest: 1 }, { window: false })
    expect(q('git-station')).not.toBeNull()
    expect(wrapper.emitted('station-open')).toEqual([[true]])
    await clickEl(q('git-station')!.closest('.ui-modeless-panel')!.querySelector<HTMLElement>('[data-modeless-action="close"]'))
    expect(q('git-station')).toBeNull()
    expect(wrapper.emitted('station-open')).toEqual([[true], [false]])
  })

  it('0 everywhere: numbers only, no repeated "nothing" lines, Diff still without a count', async () => {
    const t = setup({ status: worktreeStatus({ files: [] }), merge: manualMergeView({ aheadOfTarget: 0, mergeNeeded: false }) })
    await mountWorktree(t, {}, { window: false })
    expect([text('git-worktree-summary-changed'), text('git-worktree-summary-merge')]).toEqual(['0', '0'])
    expect(text('git-worktree-summary-changed')).toBe('0')
    expect(text('git-worktree')).not.toMatch(/Stage된 파일 없음|반영할 커밋 없음|변경 없음|0개$/)
  })

  it('no workspace: the entries stay without counts; the window says what is left', async () => {
    const t = setup({ status: worktreeStatus({ worktreeAvailable: false, files: [], worktreeToken: null, indexToken: null }) })
    await mountWorktree(t, {}, { window: false })
    expect(text('git-worktree-unavailable')).toBe('작업 공간 없음(정리된 그룹)')
    expect(entries()).toHaveLength(2)
    expect(q('git-quick-actions')).toBeNull()
    await openGitWindowTab('merge')
    await clickEl(windowTab('files'))
    expect(panel('files')!.querySelector('[data-test="git-window-unavailable"]')).not.toBeNull()
    expect(q('git-commit-bar')).toBeNull()
    await clickEl(windowTab('merge'))
    expect(q('git-apply')).not.toBeNull()
  })
})

describe('Git modeless', () => {
  it('every entry opens the same one window, same size, on its own tab; the top tabs switch and mark the active one', async () => {
    const t = setup()
    const w = await mountWorktree(t, {}, { window: false })
    const sizes: string[] = []
    for (const tab of ['files', 'merge', 'diff', 'status']) {
      await openGitWindowTab(tab)
      expect(qa('[data-test="git-window"]')).toHaveLength(1)
      expect(q('git-window')!.dataset.tab).toBe(tab)
      expect(shown(panel(tab))).toBe(true)
      expect(qa('[data-test="git-window-panel"]').filter(shown)).toHaveLength(1)
      sizes.push(`${shell()!.style.width} × ${shell()!.style.height}`)
    }
    expect(new Set(sizes)).toEqual(new Set(['700px × 560px']))
    expect(qa('[data-test="git-window-tab"]').map((b) => b.textContent?.trim())).toEqual(['파일 관리', 'Base 반영', 'Diff', '상태'])
    await clickEl(windowTab('merge'))
    expect(qa('[data-test="git-window-tab"]').map((b) => [b.dataset.tab, b.getAttribute('aria-selected'), b.classList.contains('is-active')])).toEqual([
      ['files', 'false', false],
      ['merge', 'true', true],
      ['diff', 'false', false],
      ['status', 'false', false],
    ])
    expect(windowTab('merge')!.getAttribute('aria-selected')).toBe('true')
    // Never the Center canvas: opening and switching raise no open-diff intent.
    expect(w.emitted('open-diff')).toBeUndefined()
  })

  it('a switch keeps the tab context — the selection, the typed message and the search', async () => {
    const t = setup({ status: worktreeStatus({ files: [worktreeFile('src/a.ts'), staged('src/b.ts')] }) })
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('files')
    await typeInto('git-changes-search-input', 'src/')
    await clickEl(document.body.querySelector<HTMLElement>('[data-test="git-row"][data-path="src/a.ts"] [data-test="git-row-select"]'))
    await typeInto('git-commit-message', 'wip')
    await clickEl(windowTab('status'))
    await clickEl(windowTab('files'))
    expect((q('git-changes-search-input') as HTMLInputElement).value).toBe('src/')
    expect(text('git-selected-count')).toBe('선택 1개')
    expect((q('git-commit-message') as HTMLInputElement).value).toBe('wip')
  })

  it('←/→ on the tabs move between them', async () => {
    const t = setup()
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('status')
    windowTab('status')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }))
    await settle()
    expect(q('git-window')!.dataset.tab).toBe('files')
    windowTab('files')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }))
    await settle()
    expect(q('git-window')!.dataset.tab).toBe('status')
  })

  it('the `Diff` tab reads the target list when shown, not before; closing lets the pane go', async () => {
    const t = setup()
    await mountWorktree(t, {}, { window: false })
    expect(countWorktree(t.wt, 'loadTargetChanges')).toBe(0)
    // The footer `Diff` entry opens the window on `Diff`, which reads the list then.
    await openGitWindowTab('status')
    expect(countWorktree(t.wt, 'loadTargetChanges')).toBe(1)
    await clickEl(windowTab('diff'))
    expect(countWorktree(t.wt, 'loadTargetChanges')).toBe(1)
    await clickEl(closeButton())
    expect(q('git-window')).toBeNull()
    // Closed, a refresh reads no comparison list.
    await click('git-refresh')
    expect(countWorktree(t.wt, 'loadTargetChanges')).toBe(1)
  })

  it("minimize keeps the window and its tab; an entry brings it back on that entry's tab", async () => {
    const t = setup()
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('merge')
    await clickEl(minimizeButton())
    expect(shell()!.classList.contains('is-minimized')).toBe(true)
    await openGitWindowTab('status')
    expect(shell()!.classList.contains('is-minimized')).toBe(false)
    expect(q('git-window')!.dataset.tab).toBe('status')
  })

  it('a Flow switch closes the window; the gate closing takes it away', async () => {
    const t = setup()
    const w = await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('files')
    await w.setProps({ flow: { groupId: 'p.m.0002', name: 'B' } })
    await settle()
    expect(q('git-window')).toBeNull()
    await openGitWindowTab('files')
    expect(q('git-window')).not.toBeNull()
    await w.setProps({ flow: null })
    await settle()
    expect(q('git-window')).toBeNull()
  })
})

describe('Git modeless — opened again, in front, on screen', () => {
  it('closed and opened again, it reads the worktree again: files, counts, merge judgment and follow-up Push are the server values now', async () => {
    const t = setup({ status: worktreeStatus({ files: [worktreeFile('src/a.ts')] }), merge: manualMergeView({ aheadOfTarget: 1 }) })
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('files')
    await clickEl(windowTab('merge'))
    expect(text('git-apply-ahead')).toBe('1')
    expect(disabled('git-apply-merge')).toBe(false)
    expect(q('git-apply-reason')).toBeNull()
    expect(q('git-result-push')).toBeNull()
    await clickEl(closeButton())
    expect(q('git-window')).toBeNull()

    // Meanwhile, outside this screen: another file, a Stage, a commit and a merge result waiting for its Push.
    t.wt.db.status = worktreeStatus({ files: [worktreeFile('src/a.ts'), staged('src/b.ts')], worktreeToken: 'wt-9', indexToken: 'ix-9' })
    t.wt.db.merge = manualMergeView({
      aheadOfTarget: 2,
      canMerge: false,
      blocked: [{ code: 'uncommitted_changes', reason: null, details: noDetails({ count: 2 }) }],
      uncommitted: { blocking: 2, counts: { unstaged: 1 }, protectedUncommitted: 0, reason: null },
    })
    t.wt.db.results = mergeResults({ results: [mergeResultRow()] })
    const before = reads(t)

    await openGitWindowTab('files')
    reads(t).forEach((n, i) => expect(n).toBeGreaterThan(before[i]))
    expect([text('git-worktree-summary-changed'), text('git-worktree-summary-merge')]).toEqual(['2', '2'])
    expect(qa('[data-test="git-row"]').map((r) => r.dataset.path).sort()).toEqual(['src/a.ts', 'src/b.ts'])
    await clickEl(windowTab('merge'))
    // The merge is blocked now and a merge result waits for its Push.
    expect(disabled('git-apply-merge')).toBe(true)
    expect(text('git-apply-reason')).toContain('미커밋 변경 2개')
    expect(q('git-result-push')).not.toBeNull()
    expect(text('git-apply-ahead')).toBe('2')
    await clickEl(windowTab('status'))
    expect([text('git-status-changed'), text('git-status-staged'), text('git-status-ahead')]).toEqual(['2', '1', '2'])

    // Switching tabs reads nothing more.
    const settled = reads(t)
    await clickEl(windowTab('files'))
    await clickEl(windowTab('merge'))
    expect(reads(t)).toEqual(settled)
  })

  it('opened again on `Diff`, the comparison list is read once more with the rest', async () => {
    const t = setup()
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('diff')
    expect(countWorktree(t.wt, 'loadTargetChanges')).toBe(1)
    await clickEl(closeButton())
    await openGitWindowTab('diff')
    expect(countWorktree(t.wt, 'loadTargetChanges')).toBe(2)
  })

  it('asked again by any entry, or restored, it comes in front of another modeless window', async () => {
    const t = setup()
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('files')
    const other = mount(ModelessShell, { props: { open: true, title: 'other' }, attachTo: document.body })
    await settle()
    for (const tab of ['files', 'merge', 'diff', 'status']) {
      await pressOther()
      expect(z(shell()), tab).toBeLessThan(z(otherShell()))
      await openGitWindowTab(tab)
      expect(z(shell()), tab).toBeGreaterThan(z(otherShell()))
      expect(q('git-window')!.dataset.tab).toBe(tab)
    }
    // Minimized, the other in front: restored from its titlebar…
    await clickEl(minimizeButton())
    await pressOther()
    expect(z(shell())).toBeLessThan(z(otherShell()))
    await clickEl(restoreButton())
    expect(shell()!.classList.contains('is-minimized')).toBe(false)
    expect(z(shell())).toBeGreaterThan(z(otherShell()))
    // …or from an entry.
    await clickEl(minimizeButton())
    await pressOther()
    await openGitWindowTab('merge')
    expect(shell()!.classList.contains('is-minimized')).toBe(false)
    expect(z(shell())).toBeGreaterThan(z(otherShell()))
    other.unmount()
  })

  it('on a 640 × 480 screen it opens inside it: titlebar controls, tabs and the body all reachable', async () => {
    setViewport(640, 480)
    const t = setup()
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('files')
    const b = box(shell()!)
    expect([b.left >= 0, b.top >= 0, b.right <= 640, b.bottom <= 480]).toEqual([true, true, true, true])
    expect(b.width).toBeLessThan(700)
    expect(b.height).toBeLessThan(560)
    for (const label of ['minimize', 'close']) expect(shell()!.querySelector(`button[data-modeless-action="${label}"]`), label).not.toBeNull()
    expect(qa('[data-test="git-window-tab"]')).toHaveLength(4)
    expect(q('git-commit-bar')).not.toBeNull()
  })

  it('a normal screen keeps 700 × 560; made smaller while open it shrinks and moves inside, keeping its tab and input; restored, it fits', async () => {
    setViewport(1280, 800)
    // the message opens once something is staged.
    const t = setup({ status: worktreeStatus({ files: [staged('src/a.ts')] }) })
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('files')
    expect(box(shell()!)).toMatchObject({ left: 200, top: 88, width: 700, height: 560 })
    await typeInto('git-commit-message', 'wip')

    setViewport(640, 480)
    await settle()
    let b = box(shell()!)
    expect([b.left >= 0, b.top >= 0, b.right <= 640, b.bottom <= 480]).toEqual([true, true, true, true])
    expect(q('git-window')!.dataset.tab).toBe('files')
    expect((q('git-commit-message') as HTMLInputElement).value).toBe('wip')

    await clickEl(minimizeButton())
    setViewport(480, 360)
    await clickEl(restoreButton())
    b = box(shell()!)
    expect([b.left >= 0, b.top >= 0, b.right <= 480, b.bottom <= 360]).toEqual([true, true, true, true])
    expect((q('git-commit-message') as HTMLInputElement).value).toBe('wip')

    // Closed and opened again on a normal screen: the v27 size and place again.
    await clickEl(closeButton())
    setViewport(1280, 800)
    await openGitWindowTab('status')
    expect(box(shell()!)).toMatchObject({ left: 200, top: 88, width: 700, height: 560 })
  })
})

describe('`Status` tab', () => {
  it('three numbers and four rows from the session — never a fixed branch', async () => {
    const status: WorktreeStatus = worktreeStatus({ branch: 'flowgate_v02_0042', files: [worktreeFile('a.ts'), staged('b.ts')] })
    const t = setup({ status, merge: manualMergeView({ aheadOfTarget: 0, mergeNeeded: false }) })
    await mountWorktree(t, {}, { window: false })
    await openGitWindowTab('status')
    expect([text('git-status-changed'), text('git-status-staged'), text('git-status-ahead')]).toEqual(['2', '1', '0'])
    expect(text('git-status-worktree')).toBe('flowgate_v02_0042')
    expect(text('git-status-target')).toBe('v0.2 (기본)')
    expect(text('git-status-state')).toBe('반영할 커밋 없음')
    expect(qa('[data-test="git-status"] dt').map((d) => d.textContent)).toEqual(['Worktree', '플로우 베이스', '머지 대상', '상태'])
  })
})
