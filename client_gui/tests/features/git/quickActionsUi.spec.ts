import { describe, expect, it } from 'vitest'
import { createGitSourceFake, type SourceCall } from '@testkit/seed/features/git/gitSourceFake'
import { mountPanel } from '@testkit/seed/features/git/gitPanelScreen'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { settle } from '@testkit/time/settle'

// The quick execution's layout: the collapsed file list, its search, the commit scope and the read-only Flow.

const count = (fake: { calls: SourceCall[] }, method: string) => fake.calls.filter((call) => call.method === method).length

async function setup(readOnly = false) {
  const wt = createWorktreeSourceFake({
    status: worktreeStatus({ files: Array.from({ length: 100 }, (_, i) => worktreeFile(`src/file-${i}.ts`)) }),
  })
  const git = createGitSourceFake({}, { worktree: wt.source })
  const wrapper = await mountPanel(git, { readOnly })
  return { wrapper, wt }
}

describe('quick execution UI', () => {
  it('starts collapsed and filters a hundred files without any network fetch', async () => {
    const { wrapper: w, wt } = await setup()
    expect((w.find('[data-test=git-individual-rows]').element as HTMLElement).style.display).toBe('none')
    await w.find('[data-test=git-files-toggle]').trigger('click')
    await settle()
    expect(w.findAll('[data-test=git-file-list] label')).toHaveLength(100)
    await w.find('[data-test=git-file-search]').setValue('file-99')
    await settle()
    expect(w.findAll('[data-test=git-file-list] label')).toHaveLength(1)
    expect(w.find('[data-test=git-file-list]').text()).toContain('src/file-99.ts')
    expect(count(wt, 'fetchRefs')).toBe(0)
  })

  it('runs commit scope from the panel and leaves merge and push untouched', async () => {
    const { wrapper: w, wt } = await setup()
    await w.find('[data-test=git-scopes] button').trigger('click')
    await w.find('[data-test=git-message]').setValue('commit selected files')
    await w.find('[data-test=git-execute]').trigger('click')
    await settle(2)
    expect(count(wt, 'commit')).toBe(1)
    expect(count(wt, 'manualMerge')).toBe(0)
    expect(count(wt, 'pushMergeResult')).toBe(0)
    expect(w.findAll('[data-test=git-execution-steps] .st.done').map((step) => step.text())).toEqual(['커밋'])
    expect(w.find('[data-test=git-execution-result]').exists()).toBe(false)
  })

  it('opens and closes the individual actions from the icon of the footer row', async () => {
    const { wrapper: w } = await setup()
    const rows = w.find('[data-test=git-individual-rows]').element as HTMLElement
    const toggle = w.find('.gq-footer [data-test=git-individual]')
    expect([toggle.element.tagName, toggle.attributes('title'), toggle.attributes('aria-expanded')]).toEqual(['BUTTON', '개별 실행', 'false'])
    await toggle.trigger('click')
    expect([rows.style.display, toggle.attributes('aria-expanded')]).toEqual(['', 'true'])
    await toggle.trigger('click')
    expect(rows.style.display).toBe('none')
  })

  it('offers no writable execution on a read-only Flow', async () => {
    const { wrapper: w, wt } = await setup(true)
    expect(w.find<HTMLButtonElement>('[data-test=git-execute]').element.disabled).toBe(true)
    expect(count(wt, 'stage')).toBe(0)
  })
})
