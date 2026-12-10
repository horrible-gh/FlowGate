import { describe, expect, it } from 'vitest'
import type { ProjectGitStatus } from '@/features/project'
import { click, countOf, GROUP, q, qa, text, typeInto } from '@testkit/seed/features/git/gitPanelScreen'
import { gitError, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import {
  clickEl,
  counts,
  callsOfWorktree,
  countWorktree,
  inRow,
  mountWorktree,
  many,
  openFiles,
  rowEl,
  setupWorktree,
  staged,
} from '@testkit/seed/features/git/worktreePanelScreen'

describe('worktree area gate and first look', () => {
  it('appears below the panel once git/status says Git on, with the summary and four entries; the list and commit line sit in the Git modeless', async () => {
    const t = setupWorktree()
    await mountWorktree(t, {}, { window: false })
    expect(q('git-worktree')).not.toBeNull()
    expect(text('git-worktree-summary-changed')).toBe('1')
    expect(text('git-worktree-summary-merge')).toBe('1')
    expect(q('git-worktree-chip')).toBeNull()
    expect(q('git-changes')).toBeNull()
    expect(q('git-commit-bar')).toBeNull()
    expect(countWorktree(t.wt, 'loadStatus')).toBe(1)
    expect(countWorktree(t.wt, 'loadManualMerge')).toBe(1)
    expect(countWorktree(t.wt, 'loadMergeResults')).toBe(1)
    await openFiles()
    expect(q('git-changes-viewport')).not.toBeNull()
    expect(rowEl('src/a.ts')).not.toBeNull()
    expect(q('git-commit-bar')).not.toBeNull()
    // opening the Git modeless reads the worktree once more.
    expect(countWorktree(t.wt, 'loadStatus')).toBe(2)
    expect(countWorktree(t.wt, 'loadManualMerge')).toBe(2)
    expect(countWorktree(t.wt, 'loadMergeResults')).toBe(2)
    // The Diff tab (the footer entry) reads its list once when the window opens.
    expect(countWorktree(t.wt, 'loadTargetChanges')).toBe(1)
  })

  it('shows nothing before the first git/status answer, nor over Git off or a failed read', async () => {
    const t = setupWorktree()
    const answer = deferred<ProjectGitStatus | null>()
    t.fake.once('loadStatus', () => answer.promise)
    const first = await mountWorktree(t)
    expect(q('git-worktree')).toBeNull()
    expect(countWorktree(t.wt, 'loadStatus')).toBe(0)
    answer.resolve(gitStatus())
    await settle()
    expect(q('git-worktree')).not.toBeNull()
    first.unmount()

    const off = setupWorktree(undefined, gitStatus({ enabled: false }))
    const second = await mountWorktree(off)
    expect(q('git-unlinked')).not.toBeNull()
    expect(q('git-worktree')).toBeNull()
    expect(countWorktree(off.wt, 'loadStatus')).toBe(0)
    second.unmount()

    const failed = setupWorktree(undefined, undefined, { loadStatus: async () => { throw gitError(500, 'git_error') } })
    await mountWorktree(failed)
    expect(q('git-status-error')).not.toBeNull()
    expect(q('git-worktree')).toBeNull()
    expect(countWorktree(failed.wt, 'loadStatus')).toBe(0)
  })

  it('header refresh and coming into view read both sessions', async () => {
    const t = setupWorktree()
    const w = await mountWorktree(t, { active: false }, { window: false })
    await click('git-refresh')
    expect(countOf(t.fake, 'loadStatus')).toBe(2)
    expect(countWorktree(t.wt, 'loadStatus')).toBe(2)
    await w.setProps({ active: true })
    await settle()
    expect(countWorktree(t.wt, 'loadStatus')).toBe(3)
    expect(countWorktree(t.wt, 'loadMergeResults')).toBe(3)
  })

  it('no workspace (W2): one line, no file list, no commit line', async () => {
    const t = setupWorktree(worktreeStatus({ worktreeAvailable: false, files: [], worktreeToken: null, indexToken: null }))
    await mountWorktree(t)
    expect(text('git-worktree-unavailable')).toBe('작업 공간 없음(정리된 그룹)')
    expect(q('git-changes')).toBeNull()
    expect(q('git-commit-bar')).toBeNull()
  })

  it('an E1 read failure shows a retry line; retry reads again', async () => {
    const t = setupWorktree()
    t.wt.once('loadStatus', async () => {
      throw gitError(500, 'git_error')
    })
    await mountWorktree(t)
    expect(text('git-worktree-error')).toContain('작업 공간 상태를 읽지 못했습니다.')
    await click('git-worktree-retry')
    await openFiles()
    expect(q('git-changes')).not.toBeNull()
  })
})

describe('changed-files accordion with 100+ files', () => {
  it('1000 files show E1 header numbers, the first folder open, one page per folder, more, search and the filter', async () => {
    const t = setupWorktree(worktreeStatus({ files: many(10, 100) }))
    await mountWorktree(t)
    expect(text('git-changes-count')).toBe('1000')
    const folders = qa('[data-test="git-folder"]')
    expect(folders).toHaveLength(10)
    expect(folders.map((f) => f.dataset.open)).toEqual(['true', ...Array(9).fill('false')])
    expect(qa('[data-test="git-row"]')).toHaveLength(10)
    expect(text('git-folder-more')).toBe('90개 더 있음 · 10개씩 더 보기')
    await click('git-folder-more')
    expect(qa('[data-test="git-row"]')).toHaveLength(20)
    // Search opens every matching folder; the section count reads "matched / total".
    await typeInto('git-changes-search-input', 'FILE_027')
    expect(qa('[data-test="git-folder"]').every((f) => f.dataset.open === 'true')).toBe(true)
    expect(qa('[data-test="git-row"]')).toHaveLength(10)
    expect(text('git-section-changes-count')).toBe('10 / 1000')
    // Filter: new files only.
    await typeInto('git-changes-search-input', '')
    const select = q('git-changes-filter') as HTMLSelectElement
    select.value = '?'
    select.dispatchEvent(new Event('change'))
    await settle()
    expect(text('git-section-changes-count')).toBe(`${12 * 10} / 1000`)
    expect(qa('[data-test="git-row-letter"]').every((e) => e.textContent === '?')).toBe(true)
    // Back to every type: the whole section again.
    select.value = 'all'
    select.dispatchEvent(new Event('change'))
    await settle()
    expect(text('git-section-changes-count')).toBe('1000')
  })

  it('the list sits in its own viewport, and the commit line stays outside it, below the list', async () => {
    const t = setupWorktree(worktreeStatus({ files: many(10, 100) }))
    await mountWorktree(t)
    for (const toggle of qa('[data-test="git-folder"][data-open="false"] [data-test="git-folder-toggle"]')) await clickEl(toggle)
    // Opening every folder still draws one page per folder, never 1000 rows.
    expect(qa('[data-test="git-row"]')).toHaveLength(100)
    const viewport = q('git-changes-viewport')!
    const bar = q('git-commit-bar')!
    expect(viewport.classList.contains('gw-viewport')).toBe(true)
    expect(viewport.contains(bar)).toBe(false)
    expect(viewport.compareDocumentPosition(bar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })
})

describe('full Stage and selection', () => {
  it('stage all sends the whole group whatever the search shows, applies the answer and reports what it skipped', async () => {
    const files = [worktreeFile('src/a.ts'), worktreeFile('src/b.ts')]
    const t = setupWorktree(worktreeStatus({ files, counts: counts({ changed: 2, unstaged: 2, hidden: 2 }) }))
    await mountWorktree(t)
    await typeInto('git-changes-search-input', 'nothing-matches')
    await click('git-changes-stage-all')
    expect(countWorktree(t.wt, 'stage')).toBe(1)
    expect(callsOfWorktree(t.wt, 'stage')).toContainEqual([GROUP, { all: true }, 'wt-1'])
    expect(text('git-changes-staged')).toBe('2')
    expect(text('git-changes-notice')).toContain('보호·불가 항목 2개는 건너뜀')
  })

  it('selection sends only what each row may do; success clears it, a refusal keeps it and reads again', async () => {
    const t = setupWorktree(
      worktreeStatus({
        files: [
          worktreeFile('a.ts'),
          worktreeFile('b.ts'),
          worktreeFile('lock.ts', { fileClass: 'managed', protectedReason: 'managed', canStage: false, canRevert: false }),
          staged('mg.ts', { fileClass: 'managed', protectedReason: 'managed' }),
        ],
      }),
    )
    await mountWorktree(t)
    expect((inRow('lock.ts', 'git-row-select') as HTMLInputElement).disabled).toBe(true)
    expect(inRow('lock.ts', 'git-row-stage')).toBeNull()
    expect(text('git-row-tag')).toBe('🔒')
    // A managed row is never checked, even for its Stage release; its own − (the server's can_unstage) is still there.
    expect((inRow('mg.ts', 'git-row-select', 'staged') as HTMLInputElement).disabled).toBe(true)
    expect(inRow('mg.ts', 'git-row-unstage', 'staged')).not.toBeNull()
    await clickEl(inRow('a.ts', 'git-row-select'))
    expect(text('git-selected-count')).toBe('선택 1개')
    await click('git-stage-selected')
    expect(callsOfWorktree(t.wt, 'stage')).toContainEqual([GROUP, { paths: ['a.ts'] }, 'wt-1'])
    expect(q('git-selected-count')).toBeNull()

    await clickEl(inRow('b.ts', 'git-row-select'))
    t.wt.once('stage', async () => {
      throw gitError(409, 'path_protected')
    })
    const reads = countWorktree(t.wt, 'loadStatus')
    await click('git-stage-selected')
    expect(text('git-selected-count')).toBe('선택 1개')
    expect(countWorktree(t.wt, 'loadStatus')).toBe(reads + 1)
    expect(text('git-changes-notice')).toContain('보호 파일이라 처리할 수 없습니다.')
    expect(countWorktree(t.wt, 'stage')).toBe(2)
  })

  it('select-all checks the matching rows, and a second press clears the selection', async () => {
    const t = setupWorktree(worktreeStatus({ files: [worktreeFile('src/a.ts'), worktreeFile('src/b.ts'), worktreeFile('docs/c.md')] }))
    await mountWorktree(t)
    await typeInto('git-changes-search-input', 'src/')
    expect(text('git-select-all')).toBe('전체 선택')
    await click('git-select-all')
    expect(text('git-selected-count')).toBe('선택 2개')
    expect(text('git-select-all')).toBe('선택 해제')
    await click('git-select-all')
    expect(q('git-selected-count')).toBeNull()
  })
})
