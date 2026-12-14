import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
// What the Project Explorer shows after a File menu open while its search hides the target.
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { useProjectStore } from '@/features/project'
import {
  chooseCommand, chooseRecent, clickIn, dialog, doubleClick, explorerRow, flowTabIds, flush, get, leftDock, mountShell,
  rowLabels, serveFileMenu, serveFlowCreate, typeIn, recentEntries, openRecent,
} from '@testkit/seed/features/designer/fileMenu/fileMenuShell'

beforeEach(() => {
  scrollIntoViewCapture()

  serveFlowCreate(serveFileMenu())
})

const search = (w: VueWrapper) => get(w, 'project-explorer-search')
const searchValue = (w: VueWrapper) => (search(w).element as HTMLInputElement).value

/** A Flow opened, then a search typed. */
async function openAndSearch(w: VueWrapper, query: string) {
  await doubleClick(w, 'UI 개선')
  await doubleClick(w, 'Designer v0.2')
  expect((search(w).element as HTMLInputElement).disabled).toBe(false)
  await search(w).setValue(query)
  await flush()
}

describe('Explorer visibility after a File menu open', () => {
  it('clears the search when Open Flow targets a Flow the search hides: the opened Flow is selected and active', async () => {
    const w = await mountShell()
    await openAndSearch(w, 'engine')
    expect(rowLabels(w)).toEqual(['Alpha', 'core', 'Engine'])

    await chooseCommand(w, 'flow.open')
    await clickIn('[data-test="designer-open-item"][data-id="p.ui.0002"]')
    expect(flowTabIds(w)).toEqual(['p.ui.0001', 'p.ui.0002'])
    expect(searchValue(w)).toBe('')
    expect(w.find('[data-test="project-explorer-search-clear"]').exists()).toBe(false)
    // The tree is back to what it was before the search, with the opened Flow's Group unfolded.
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2', 'Canvas', 'core'])
    expect(explorerRow(w, 'Canvas').attributes('aria-selected')).toBe('true')
    expect(explorerRow(w, 'Canvas').attributes('aria-current')).toBe('true')
  })

  it('clears the search for a recent Group outside it: the Group is selected and unfolded', async () => {
    const w = await mountShell()
    useProjectStore().recordRecentGroup({ id: 'module:p:core', name: 'core', projectId: 'p' })
    await openAndSearch(w, 'canv')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Canvas'])

    await chooseRecent(w, 'group', 'module:p:core')
    expect(searchValue(w)).toBe('')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2', 'Canvas', 'core', 'Engine'])
    expect(explorerRow(w, 'core').attributes('aria-selected')).toBe('true')
    expect(explorerRow(w, 'core').attributes('aria-expanded')).toBe('true')
    // Still the open Flow's Designer: the Group is a selection, not a work target.
    expect(explorerRow(w, 'Designer v0.2').attributes('aria-current')).toBe('true')
    expect(leftDock(w).attributes('data-unselected')).toBe('false')
  })

  it('keeps the search for a recent Flow it still shows, and shows the Flow selected and active', async () => {
    const w = await mountShell()
    await doubleClick(w, 'UI 개선')
    await doubleClick(w, 'Designer v0.2')
    await doubleClick(w, 'Canvas')
    await search(w).setValue('designer')
    await flush()
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2'])

    await chooseRecent(w, 'flow', 'p.ui.0001')
    expect(searchValue(w)).toBe('designer')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2'])
    expect(explorerRow(w, 'Designer v0.2').attributes('aria-selected')).toBe('true')
    expect(explorerRow(w, 'Designer v0.2').attributes('aria-current')).toBe('true')
  })

  it('clears a search with no result and selects the root when the shown Project is opened again from Recent', async () => {
    const w = await mountShell()
    const store = useProjectStore()
    await openAndSearch(w, 'zzz')
    expect(w.find('[data-test="project-explorer-no-results"]').exists()).toBe(true)
    expect(w.find('[data-test="project-explorer-tree"]').exists()).toBe(false)

    await chooseRecent(w, 'project', 'p')
    expect(store.currentProjectId).toBe('p')
    expect(store.explicitOpenProjectId).toBeNull()
    expect(searchValue(w)).toBe('')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2', 'Canvas', 'core'])
    expect(explorerRow(w, 'Alpha').attributes('aria-selected')).toBe('true')
    // No Project change: the open Flow and its tab stay.
    expect(flowTabIds(w)).toEqual(['p.ui.0001'])
    expect(explorerRow(w, 'Designer v0.2').attributes('aria-current')).toBe('true')
  })

  it('clears the search on New Flow so the new Flow is seen when the tree lands', async () => {
    const w = await mountShell()
    await openAndSearch(w, 'canv')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Canvas'])

    await chooseCommand(w, 'flow.new')
    const select = dialog('[data-test="designer-flow-create-group"]') as HTMLSelectElement
    select.value = 'module:p:core'
    select.dispatchEvent(new Event('change', { bubbles: true }))
    await typeIn('[data-test="designer-flow-create-title"]', 'Scheduler')
    await clickIn('[data-test="designer-flow-create-submit"]')
    await flush()
    expect(document.querySelector('[data-test="designer-flow-create"]')).toBeNull()
    expect(searchValue(w)).toBe('')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2', 'Canvas', 'core', 'Engine', 'Scheduler'])
    expect(explorerRow(w, 'Scheduler').attributes('aria-selected')).toBe('true')
    expect(explorerRow(w, 'Scheduler').attributes('aria-current')).toBe('true')
    expect(recentEntries(await openRecent(w, 'group'))).toEqual([['module:p:core', 'core'], ['module:p:ui', 'UI 개선']])
  })
})
