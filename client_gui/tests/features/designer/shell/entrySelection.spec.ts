import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
import { beforeEach, describe, expect, it } from 'vitest'
import { ProjectExplorer } from '@/features/designer'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import { byTest, shellProject } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { mountShellEntry, remountShell } from '@testkit/seed/features/designer/shell/shellEntry'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import {
  clickExplorerRow,
  expectNoSelectionUi,
  treeLabels,
  treeRow,
} from '@testkit/seed/features/designer/shell/unselectedShellChecks'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  scrollIntoViewCapture()

  prepareShell()
})

// Opening the Designer in a Project context is not a selection: no Project / Group / Flow row is selected.
// F148 marks the active Project independently. Only an explicit click creates a selection.
describe('Designer entry: no default Explorer selection', () => {
  it('shows the entered Project tree with nothing selected and a distinct active Project band', async () => {
    const wrapper = await mountShellEntry()

    // The tree itself is displayed: Project root open, Groups listed.
    expect(treeLabels(wrapper)).toEqual(['Alpha', 'UI 개선'])
    expect(treeRow(wrapper, 'Alpha').attributes('aria-expanded')).toBe('true')
    expectNoSelectionUi(wrapper)
    expect(treeRow(wrapper, 'Alpha').attributes('aria-selected')).toBe('false')
    expect(byTest(wrapper, 'designer-left-dock').text()).not.toContain('현재')
  })

  it('keeps the Project context: the Explorer and the Shell still work on the entered Project', async () => {
    const wrapper = await mountShellEntry()

    expect(wrapper.getComponent(ProjectExplorer).props('projectId')).toBe('p')
    const treeReads = apiFake.requests.filter((request) => request.path === '/api/v1/projects/p/groups/tree')
    expect(treeReads.map((request) => request.query)).toContainEqual({ include_terminal: 'false', include_archived: 'false', force: 'false' })
    expect(useProjectStore().currentProjectId).toBe('p')
    // No Flow is opened just by entering.
    expect(wrapper.find('[data-test="designer-workspace-flow"]').exists()).toBe(false)
  })

  it('creates a selection only after an explicit click, without touching the Project context', async () => {
    const wrapper = await mountShellEntry()
    expectNoSelectionUi(wrapper)

    await clickExplorerRow(wrapper, 'Alpha')
    expect(treeRow(wrapper, 'Alpha').attributes('aria-selected')).toBe('true')
    expect(treeRow(wrapper, 'Alpha').find('.explorer-row').classes()).toContain('is-selected')
    // Selecting is not "current": still no badge / text, and the context is unchanged.
    expect(byTest(wrapper, 'project-explorer-tree').find('.ui-badge').exists()).toBe(false)
    expect(byTest(wrapper, 'project-explorer-tree').text()).not.toContain('현재')
    expect(useProjectStore().currentProjectId).toBe('p')
    // The same single click also closes the (open) Project root; another opens it.
    expect(treeRow(wrapper, 'Alpha').attributes('aria-expanded')).toBe('false')
    await clickExplorerRow(wrapper, 'Alpha')
    expect(treeRow(wrapper, 'Alpha').attributes('aria-expanded')).toBe('true')
    expect(treeRow(wrapper, 'Alpha').attributes('aria-selected')).toBe('true')

    await clickExplorerRow(wrapper, 'UI 개선')
    expect(treeRow(wrapper, 'UI 개선').attributes('aria-selected')).toBe('true')
    expect(treeRow(wrapper, 'Alpha').attributes('aria-selected')).toBe('false')
  })

  it('a Project context change retains the old root and its selection', async () => {
    const wrapper = await mountShellEntry()
    await clickExplorerRow(wrapper, 'Alpha')
    expect(treeRow(wrapper, 'Alpha').attributes('aria-selected')).toBe('true')

    useProjectStore().setCurrentProject(shellProject('q', 'Beta'))
    await settle(6)

    expect(treeLabels(wrapper)).toEqual(['Alpha', 'Beta', 'm'])
    expect(treeRow(wrapper, 'Alpha').attributes('aria-selected')).toBe('true')
    expect(treeRow(wrapper, 'Alpha').attributes('aria-current')).toBeUndefined()
    expect(treeRow(wrapper, 'Beta').attributes('aria-selected')).toBe('false')
    expect(treeRow(wrapper, 'Beta').attributes('aria-current')).toBe('true')
  })
})

// The Open button of the Project dialog is an explicit choice. It reaches the Designer as the store's one-shot explicit-open signal: with
// it the entered Project is selected; without it (Sidebar / card entry) the unselected start stays. A selection is not a
// work target (only an open Flow is), so the Designer stays in its initial state either way.
describe('Designer entry after the Project dialog Open', () => {
  it('selects the opened Project in the Explorer; the Designer still waits for an open Flow', async () => {
    const wrapper = await mountShellEntry('p', 'p')

    expect(treeLabels(wrapper)).toEqual(['Alpha', 'UI 개선'])
    expect(treeRow(wrapper, 'Alpha').attributes('aria-selected')).toBe('true')
    expect(treeRow(wrapper, 'Alpha').find('.explorer-row').classes()).toContain('is-selected')
    expect(treeRow(wrapper, 'UI 개선').attributes('aria-selected')).toBe('false')
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-unselected')).toBe('true')
    // Selected, not "current": still no badge / text.
    expect(byTest(wrapper, 'project-explorer-tree').find('.ui-badge').exists()).toBe(false)
    expect(byTest(wrapper, 'project-explorer-tree').text()).not.toContain('현재')
    expect(useProjectStore().currentProjectId).toBe('p')
  })

  it('without the signal the entry stays unselected with no work target', async () => {
    const wrapper = await mountShellEntry('p')

    expectNoSelectionUi(wrapper)
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-unselected')).toBe('true')
  })

  it('consumes the signal once: a later entry without Open starts unselected again', async () => {
    const first = await mountShellEntry('p', 'p')
    expect(treeRow(first, 'Alpha').attributes('aria-selected')).toBe('true')
    expect(useProjectStore().takeExplicitOpen()).toBeNull()

    const second = await remountShell(first)
    expectNoSelectionUi(second)
    expect(byTest(second, 'designer-left-dock').attributes('data-unselected')).toBe('true')
  })

  it('ignores (and clears) a signal raised for another Project', async () => {
    const wrapper = await mountShellEntry('p', 'q')

    expectNoSelectionUi(wrapper)
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-unselected')).toBe('true')
    expect(useProjectStore().takeExplicitOpen()).toBeNull()
  })

  it("the explicit selection is still the user's: another click moves it, a Project change preserves it", async () => {
    const wrapper = await mountShellEntry('p', 'p')

    await clickExplorerRow(wrapper, 'UI 개선')
    expect(treeRow(wrapper, 'UI 개선').attributes('aria-selected')).toBe('true')
    expect(treeRow(wrapper, 'Alpha').attributes('aria-selected')).toBe('false')

    useProjectStore().setCurrentProject(shellProject('q', 'Beta'))
    await settle(6)
    expect(treeLabels(wrapper)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2', 'Canvas', 'Beta', 'm'])
    expect(treeRow(wrapper, 'UI 개선').attributes('aria-selected')).toBe('true')
    expect(treeRow(wrapper, 'Alpha').attributes('aria-current')).toBeUndefined()
    expect(treeRow(wrapper, 'Beta').attributes('aria-selected')).toBe('false')
    expect(treeRow(wrapper, 'Beta').attributes('aria-current')).toBe('true')
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-unselected')).toBe('true')
  })
})

// Before the person opens a Project with Open the Designer has no Project at all. A stored `fg_current_project_id` (v0.1 / an
// earlier session) is not restored, so no Project / Group / Flow row can appear as if it had been chosen.
describe('Designer entry with no Project opened in this session', () => {
  it('shows no Project tree even when a current Project id is stored', async () => {
    localStorage.setItem('fg_current_project_id', 'p')
    const wrapper = await mountShellEntry(null)

    expect(useProjectStore().currentProjectId).toBeNull()
    expect(wrapper.find('[data-test="project-explorer-tree"]').exists()).toBe(false)
    // The left panel says to open a Project and offers an open-Project button.
    expect(byTest(wrapper, 'project-explorer-no-project').text()).toContain('프로젝트를 여세요')
    expect(wrapper.find('[data-test="project-explorer-open-project"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-explorer-row][aria-selected="true"]')).toHaveLength(0)
    expect(wrapper.text()).not.toContain('현재')
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-unselected')).toBe('true')
    expect(apiFake.requests.filter((request) => request.path.endsWith('/groups/tree'))).toEqual([])
    // Settings access loads the active-project capability list, but does not open any project or read its tree.
    const projectReads = apiFake.requests.filter((request) => request.path === '/api/v1/projects')
    expect(projectReads.map((request) => [request.method, request.query])).toEqual([['GET', { status: 'active' }]])
    expect(useProjectStore().openProjectIds).toEqual([])
    // Left for v0.1; it does not drive the Designer.
    expect(localStorage.getItem('fg_current_project_id')).toBe('p')
  })

  it('only Open gives the Designer its Project, selected; a later plain entry shows it unselected', async () => {
    const empty = await mountShellEntry(null)
    expect(empty.find('[data-test="project-explorer-no-project"]').exists()).toBe(true)
    expect(empty.find('[data-test="project-explorer-open-project"]').exists()).toBe(true)

    // What the Project dialog does on Open.
    useProjectStore().setCurrentProject(shellProject('p', 'Alpha'))
    useProjectStore().requestExplicitOpen('p')
    const opened = await remountShell(empty)
    expect(treeLabels(opened)).toEqual(['Alpha', 'UI 개선'])
    expect(opened.find('[data-test="project-explorer-no-project"]').exists()).toBe(false)
    expect(treeRow(opened, 'Alpha').attributes('aria-selected')).toBe('true')
    // Selected, but no Flow is open, so the Designer stays unselected.
    expect(byTest(opened, 'designer-left-dock').attributes('data-unselected')).toBe('true')

    const again = await remountShell(opened)
    expect(treeLabels(again)).toEqual(['Alpha', 'UI 개선'])
    expectNoSelectionUi(again)
    expect(byTest(again, 'designer-left-dock').attributes('data-unselected')).toBe('true')
  })
})
