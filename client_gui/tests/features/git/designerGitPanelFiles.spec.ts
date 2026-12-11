import { describe, expect, it } from 'vitest'
import type { WorktreeFile } from '@/features/git/types'
import { buildSections, folderSelection, isSelectable, type WorktreeListOptions } from '@/features/git/worktreeList'
import { click, GROUP, q, qa, text, typeInto } from '@testkit/seed/features/git/gitPanelScreen'
import { worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import {
  callsOfWorktree,
  clickEl,
  countWorktree,
  inRow,
  mountWorktree,
  setupWorktree,
  staged,
} from '@testkit/seed/features/git/worktreePanelScreen'
import { settle } from '@testkit/time/settle'

const filesPanel = () => document.body.querySelector<HTMLElement>('[data-test="git-window-panel"][data-tab="files"]')!
const folderEl = (folder: string, section = 'changes') =>
  document.body.querySelector<HTMLElement>(`[data-test="git-section-${section}"] [data-test="git-folder"][data-folder="${folder}"]`)!
const folderBox = (folder: string, section = 'changes') =>
  folderEl(folder, section).querySelector<HTMLInputElement>('[data-test="git-folder-select"]')!
const folderToggle = (folder: string) => folderEl(folder).querySelector<HTMLElement>('[data-test="git-folder-toggle"]')!
const rowBox = (path: string, section = 'changes') => inRow(path, 'git-row-select', section) as HTMLInputElement
const bulk = () => [...q('git-changes-bulk')!.children].map((c) => (c as HTMLElement).dataset.test)
const message = () => q<HTMLInputElement>('git-commit-message')!
const ai = () => q<HTMLButtonElement>('git-commit-ai')!
const commit = () => q<HTMLButtonElement>('git-commit')!

const managed = (path: string) =>
  worktreeFile(path, { fileClass: 'managed', protectedReason: 'managed', canStage: false, canRevert: false })

/** `folders` × `per` files under pkg/fNN; the first file of each folder is a FlowGate-managed one. */
function many(folders: number, per: number): WorktreeFile[] {
  const files: WorktreeFile[] = []
  for (let f = 0; f < folders; f++) {
    for (let i = 0; i < per; i++) {
      const path = `pkg/f${String(f).padStart(2, '0')}/file_${String(i).padStart(3, '0')}.ts`
      files.push(i === 0 ? managed(path) : worktreeFile(path))
    }
  }
  return files
}

describe('File management — 100+ files stay inside the window', () => {
  it('150 files: one page of the first folder, more, fold per folder, search and type filter — all in the viewport above the commit line', async () => {
    const t = setupWorktree(worktreeStatus({ files: many(6, 25) }))
    await mountWorktree(t)
    expect([text('git-changes-count'), text('git-changes-staged')]).toEqual(['150', '0'])
    const viewport = q('git-changes-viewport')!
    expect(filesPanel().contains(viewport)).toBe(true)
    expect(qa('[data-test="git-folder"]')).toHaveLength(6)
    expect(qa('[data-test="git-folder"]').map((f) => f.dataset.open)).toEqual(['true', 'false', 'false', 'false', 'false', 'false'])
    expect(qa('[data-test="git-row"]')).toHaveLength(10)
    expect(qa('[data-test="git-row"]').every((r) => viewport.contains(r))).toBe(true)
    expect(text('git-folder-more')).toBe('15개 더 있음 · 10개씩 더 보기')
    await click('git-folder-more')
    expect(qa('[data-test="git-row"]')).toHaveLength(20)
    // The fold button of another folder opens it; nothing gets selected by it.
    await clickEl(folderToggle('pkg/f01'))
    expect(folderEl('pkg/f01').dataset.open).toBe('true')
    expect(qa('[data-test="git-row"]')).toHaveLength(30)
    expect(q('git-selected-count')).toBeNull()
    // Search (always there) opens every folder it matches; the filter narrows by change type.
    await typeInto('git-changes-search-input', 'file_007')
    expect(qa('[data-test="git-row"]')).toHaveLength(6)
    expect(text('git-section-changes-count')).toBe('6 / 150')
    await typeInto('git-changes-search-input', '')
    const filter = q('git-changes-filter') as HTMLSelectElement
    filter.value = 'locked'
    filter.dispatchEvent(new Event('change'))
    await settle()
    expect(text('git-section-changes-count')).toBe('6 / 150')
    // The commit line is below the viewport, never inside it.
    const bar = q('git-commit-bar')!
    expect(viewport.contains(bar)).toBe(false)
    expect(viewport.compareDocumentPosition(bar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(filesPanel().lastElementChild).toBe(bar)
  })
})

describe('File management — folder selection', () => {
  it('the folder checkbox is apart from the fold and shows all / some / none of its selectable files', async () => {
    const t = setupWorktree(worktreeStatus({ files: many(6, 25) }))
    await mountWorktree(t)
    const head = folderEl('pkg/f00').querySelector('.gw-folder-head')!
    // Two controls: the checkbox, then the fold button (the checkbox is not inside the button).
    expect([...head.children].map((c) => (c as HTMLElement).dataset.test)).toEqual(['git-folder-select', 'git-folder-toggle'])
    expect(folderBox('pkg/f00').getAttribute('aria-label')).toBe('pkg/f00 폴더 파일 선택')
    expect([folderBox('pkg/f00').checked, folderBox('pkg/f00').indeterminate]).toEqual([false, false])

    await clickEl(rowBox('pkg/f00/file_001.ts'))
    expect([folderBox('pkg/f00').checked, folderBox('pkg/f00').indeterminate, folderBox('pkg/f00').dataset.state]).toEqual([false, true, 'some'])

    // Mixed → a press checks every selectable file of the folder, past the display limit too.
    await clickEl(folderBox('pkg/f00'))
    expect([folderBox('pkg/f00').checked, folderBox('pkg/f00').indeterminate, folderBox('pkg/f00').dataset.state]).toEqual([true, false, 'all'])
    expect(text('git-selected-count')).toBe('선택 24개')
    expect(folderEl('pkg/f00').dataset.open).toBe('true')

    // Folding keeps the selection and its state.
    await clickEl(folderToggle('pkg/f00'))
    expect(folderEl('pkg/f00').dataset.open).toBe('false')
    expect(folderBox('pkg/f00').checked).toBe(true)
    expect(text('git-selected-count')).toBe('선택 24개')

    // All → a press clears the folder.
    await clickEl(folderBox('pkg/f00'))
    expect([folderBox('pkg/f00').checked, folderBox('pkg/f00').indeterminate]).toEqual([false, false])
    expect(q('git-selected-count')).toBeNull()
  })

  it('a folded folder selects its files; Stage sends exactly them — never the managed one', async () => {
    const t = setupWorktree(worktreeStatus({ files: many(6, 25) }))
    await mountWorktree(t)
    expect(folderEl('pkg/f02').dataset.open).toBe('false')
    await clickEl(folderBox('pkg/f02'))
    expect(text('git-selected-count')).toBe('선택 24개')
    await click('git-stage-selected')
    expect(countWorktree(t.wt, 'stage')).toBe(1)
    const [gid, selection] = callsOfWorktree(t.wt, 'stage')[0] as [string, { paths: string[] }]
    expect(gid).toBe(GROUP)
    const paths = selection.paths
    expect(paths).toHaveLength(24)
    expect(paths.every((p) => p.startsWith('pkg/f02/'))).toBe(true)
    expect(paths).not.toContain('pkg/f02/file_000.ts')
    // The answer applies: those 24 are staged now and the selection is gone.
    expect(text('git-changes-staged')).toBe('24')
    expect(q('git-selected-count')).toBeNull()
  })

  it('under a search the folder checkbox selects what the search shows of it', async () => {
    const t = setupWorktree(worktreeStatus({ files: many(3, 25) }))
    await mountWorktree(t)
    await typeInto('git-changes-search-input', 'file_01')
    await clickEl(folderBox('pkg/f01'))
    expect(text('git-selected-count')).toBe('선택 10개')
    await typeInto('git-changes-search-input', '')
    expect(folderBox('pkg/f01').indeterminate).toBe(true)
  })

  it('protected files: no checkbox, not in Select all or a folder; a folder of only protected files has its checkbox off', async () => {
    const t = setupWorktree(
      worktreeStatus({
        files: [worktreeFile('src/a.ts'), managed('src/lock.ts'), managed('flowgate/m1.json'), managed('flowgate/m2.json')],
      }),
    )
    await mountWorktree(t)
    // `flowgate` is the first folder (open); `src` opens with its fold button.
    expect(folderBox('flowgate').disabled).toBe(true)
    await clickEl(folderToggle('src'))
    expect(rowBox('src/lock.ts').disabled).toBe(true)
    expect(rowBox('src/a.ts').disabled).toBe(false)
    await clickEl(folderBox('src'))
    expect(text('git-selected-count')).toBe('선택 1개')
    expect(folderBox('src').checked).toBe(true)
    await click('git-select-all')
    expect(text('git-select-all')).toBe('전체 선택')
    expect(q('git-selected-count')).toBeNull()
    await click('git-select-all')
    expect(text('git-selected-count')).toBe('선택 1개')
    // All Stage is the server's whole-group request; it skips the protected files itself.
    await click('git-changes-stage-all')
    expect(callsOfWorktree(t.wt, 'stage')).toContainEqual([GROUP, { all: true }, 'wt-1'])
    expect(text('git-changes-notice')).toContain('보호·불가 항목 3개는 건너뜀')
    expect(text('git-changes-staged')).toBe('1')
  })
})

describe('File management — selection bar', () => {
  it('left to right: Select all → Stage → Stage Unstage → All Stage / Clear all, only the active ones, the count aside', async () => {
    const t = setupWorktree(worktreeStatus({ files: [worktreeFile('src/a.ts'), worktreeFile('src/b.ts'), staged('src/s.ts')] }))
    await mountWorktree(t)
    expect(bulk()).toEqual(['git-select-all', 'git-changes-stage-all'])
    expect(text('git-select-all')).toBe('전체 선택')
    expect(text('git-changes-stage-all')).toBe('전체 Stage')
    await clickEl(rowBox('src/a.ts'))
    expect(bulk()).toEqual(['git-select-all', 'git-stage-selected', 'git-changes-stage-all', 'git-selected-count'])
    await clickEl(rowBox('src/s.ts', 'staged'))
    expect(bulk()).toEqual(['git-select-all', 'git-stage-selected', 'git-unstage-selected', 'git-changes-stage-all', 'git-selected-count'])
    expect([text('git-stage-selected'), text('git-unstage-selected'), text('git-selected-count')]).toEqual(['Stage', 'Stage 해제', '선택 2개'])
    // One colour per action (v27 gw-bulk-reset / -stage / -unstage / -all).
    expect(['git-select-all', 'git-stage-selected', 'git-unstage-selected', 'git-changes-stage-all'].map((s) => q(s)!.className)).toEqual([
      'gw-act gw-bulk-reset',
      'gw-act gw-bulk-stage',
      'gw-act gw-bulk-unstage',
      'gw-act gw-bulk-all',
    ])
    // Stage Unstage sends only the staged one of the selection.
    await click('git-unstage-selected')
    expect(callsOfWorktree(t.wt, 'unstage')).toContainEqual([GROUP, { paths: ['src/s.ts'] }, 'wt-1'])
  })

  it('nothing left to stage: Clear all takes the last place', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('src/s.ts'), staged('src/t.ts')] }))
    await mountWorktree(t)
    expect(bulk()).toEqual(['git-select-all', 'git-changes-unstage-all'])
    expect(text('git-changes-unstage-all')).toBe('전체 해제')
    await click('git-changes-unstage-all')
    expect(callsOfWorktree(t.wt, 'unstage')).toContainEqual([GROUP, { all: true }, 'wt-1'])
  })
})

describe('File management — commit line', () => {
  it('Stage 0: message, 🤖 and Commit all disabled, with no line just for that; a Stage opens message and 🤖; an empty message keeps Commit off', async () => {
    const t = setupWorktree(worktreeStatus({ files: [worktreeFile('src/a.ts')] }))
    await mountWorktree(t)
    expect([message().disabled, ai().disabled, commit().disabled]).toEqual([true, true, true])
    expect(q('git-commit-reason')).toBeNull()
    expect(text('git-commit-bar')).not.toMatch(/Stage된 파일 없음/)
    expect(filesPanel().textContent).not.toMatch(/Stage된 파일 없음/)

    await clickEl(inRow('src/a.ts', 'git-row-stage'))
    expect(text('git-changes-staged')).toBe('1')
    expect([message().disabled, ai().disabled, commit().disabled]).toEqual([false, false, true])
    await typeInto('git-commit-message', '   ')
    expect(commit().disabled).toBe(true)
    await typeInto('git-commit-message', 'feat: files')
    expect(commit().disabled).toBe(false)
    expect(countWorktree(t.wt, 'commit')).toBe(0)
  })

  it('not operable (read-only): all three disabled even with a Stage', async () => {
    const t = setupWorktree(worktreeStatus({ files: [staged('src/s.ts')] }))
    await mountWorktree(t, { readOnly: true })
    expect([message().disabled, ai().disabled, commit().disabled]).toEqual([true, true, true])
    expect(text('git-commit-reason')).toBe('읽기 전용')
  })

  it('a blocker on the commit closes the message and 🤖 too (no suggest request); one on Stage only leaves both open', async () => {
    // Stage 1, a default AI: the shared reasons keep 🤖 itself enabled, the commit area closes it.
    const blocked = setupWorktree(
      worktreeStatus({ files: [staged('src/s.ts')], blockers: [{ code: 'run_already_active', operations: ['commit'] }] }),
    )
    const blockedWrapper = await mountWorktree(blocked)
    expect([message().disabled, ai().disabled, commit().disabled]).toEqual([true, true, true])
    expect([message().title, ai().title, commit().title]).toEqual(Array(3).fill('AI 실행 중 · Git 변경 잠금'))
    expect(text('git-commit-reason')).toBe('AI 실행 중 · Git 변경 잠금')
    // The handler refuses on its own as well: a click past the disabled attribute sends nothing.
    ai().disabled = false
    await clickEl(ai())
    expect(countWorktree(blocked.wt, 'suggestCommitMessage')).toBe(0)
    blockedWrapper.unmount()
    document.body.innerHTML = ''

    // A Stage-only blocker with an empty message: message and 🤖 open, Commit waits for the message.
    const stageOnly = setupWorktree(
      worktreeStatus({ files: [staged('src/s.ts')], blockers: [{ code: 'run_already_active', operations: ['stage'] }] }),
    )
    await mountWorktree(stageOnly)
    expect([message().disabled, ai().disabled, commit().disabled]).toEqual([false, false, true])
    expect(ai().title).toBe('AI 커밋 메시지 초안 — 커밋하지 않음')
    await clickEl(ai())
    expect(countWorktree(stageOnly.wt, 'suggestCommitMessage')).toBe(1)
  })
})

describe('worktreeList — folder selection (pure)', () => {
  const options = (overrides: Partial<WorktreeListOptions> = {}): WorktreeListOptions => ({
    search: '',
    filter: 'all',
    folderMode: 'default',
    folderToggles: {},
    limits: {},
    ...overrides,
  })

  it('a folder lists every matching selectable path, folded or past the limit; managed / protected never', () => {
    const status = worktreeStatus({ files: many(2, 25) })
    const [changes] = buildSections(status, options())
    expect(changes.folders.map((f) => [f.folder, f.open, f.rows.length, f.selectable.length])).toEqual([
      ['pkg/f00', true, 10, 24],
      ['pkg/f01', false, 0, 24],
    ])
    expect(changes.folders[0].selectable).not.toContain('pkg/f00/file_000.ts')
    const [searched] = buildSections(status, options({ search: 'file_01' }))
    expect(searched.folders.map((f) => f.selectable.length)).toEqual([10, 10])
    expect(isSelectable(managed('m.ts'))).toBe(false)
    expect(isSelectable(staged('mg.ts', { fileClass: 'managed', protectedReason: 'managed' }))).toBe(false)
    expect(isSelectable(staged('s.ts'))).toBe(true)
  })

  it('folderSelection: all / some / none; an empty folder is none', () => {
    expect(folderSelection(['a', 'b'], ['a', 'b', 'c'])).toBe('all')
    expect(folderSelection(['a', 'b'], ['b'])).toBe('some')
    expect(folderSelection(['a', 'b'], ['c'])).toBe('none')
    expect(folderSelection([], ['a'])).toBe('none')
  })
})
