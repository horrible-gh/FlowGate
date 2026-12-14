import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
// The Project entries of the Designer File menu on the real Shell: Open, New, Close and Recent.
import { beforeEach, describe, expect, it } from 'vitest'
import { useProjectStore } from '@/features/project'
import {
  chooseCommand, chooseRecent, click, doubleClick, expectUnselected, explorerRow, flush, mountShell, openRecent, recentEntries,
  rowLabels, serveFileMenu,
} from '@testkit/seed/features/designer/fileMenu/fileMenuShell'

beforeEach(() => {
  scrollIntoViewCapture()
  serveFileMenu()
})

describe('File menu Project commands', () => {
  it('opens the Project Dialog for Open and asks it for the create child for New', async () => {
    const w = await mountShell()
    const store = useProjectStore()
    await chooseCommand(w, 'project.open')
    expect(store.dialogOpen).toBe(true)
    expect(store.takeCreateRequest()).toBe(false)
    store.closeDialog()

    await chooseCommand(w, 'project.new')
    expect(store.dialogOpen).toBe(true)
    expect(store.takeCreateRequest()).toBe(true)
    expect(store.takeCreateRequest()).toBe(false)
  })

  it('clears the Project context on close: no tree, no tabs, initial state, stored id gone', async () => {
    const w = await mountShell()
    await doubleClick(w, 'UI 개선')
    await doubleClick(w, 'Canvas')
    expect(w.findAll('[data-test="designer-flow-tab"]')).toHaveLength(1)

    await chooseCommand(w, 'project.close')
    expect(useProjectStore().currentProjectId).toBeNull()
    expect(localStorage.getItem('fg_current_project_id')).toBeNull()
    expect(w.find('[data-test="project-explorer-tree"]').exists()).toBe(false)
    expectUnselected(w)
  })

  it('lists the opened Projects under Recent and opens one the way Open does: current, selected in the Explorer, not activated', async () => {
    const w = await mountShell()
    const store = useProjectStore()
    expect(recentEntries(await openRecent(w, 'project'))).toEqual([['p', 'Alpha']])

    // Another Project opened (as the Dialog's Open does) goes to the front of the list.
    store.openRecentProject({ id: 'q', name: 'Beta' })
    await flush()
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'core', 'Beta', 'm'])
    expect(explorerRow(w, 'Alpha').attributes('aria-selected')).toBe('false')
    expect(explorerRow(w, 'Beta').attributes('aria-current')).toBe('true')
    expect(explorerRow(w, 'Beta').attributes('aria-selected')).toBe('true')
    expect(recentEntries(await openRecent(w, 'project'))).toEqual([['q', 'Beta'], ['p', 'Alpha']])

    await chooseRecent(w, 'project', 'p')
    expect(store.currentProjectId).toBe('p')
    expect(localStorage.getItem('fg_current_project_id')).toBe('p')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'core', 'Beta', 'm'])
    expect(explorerRow(w, 'Alpha').attributes('aria-current')).toBe('true')
    expect(explorerRow(w, 'Beta').attributes('aria-current')).toBeUndefined()
    expect(explorerRow(w, 'Alpha').attributes('aria-selected')).toBe('true')
    expectUnselected(w)
    expect(store.explicitOpenProjectId).toBeNull()

    // The same Project opened again from the list changes no Project, yet is selected again.
    await click(w, 'UI 개선')
    expect(explorerRow(w, 'Alpha').attributes('aria-selected')).toBe('false')
    await chooseRecent(w, 'project', 'p')
    expect(explorerRow(w, 'Alpha').attributes('aria-selected')).toBe('true')
    expect(store.explicitOpenProjectId).toBeNull()
    expect(recentEntries(await openRecent(w, 'project'))).toEqual([['p', 'Alpha'], ['q', 'Beta']])
  })
})
