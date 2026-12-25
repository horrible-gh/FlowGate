import { beforeEach, describe, expect, it } from 'vitest'
import { DesignerFileExplorer, ProjectExplorer } from '@/features/designer'
import { setFloating } from '@/features/designer/shell/rightDockTools'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import {
  activateCanvas,
  activeTab,
  byTest,
  doubleClick,
  explorerRow,
  mountDesignerShell,
  shellProject,
  tabNames,
} from '@testkit/seed/features/designer/shell/designerShellScreen'
import { fileTreeReads, openFileToolAsTab, prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { settle } from '@testkit/time/settle'

// The reads the permission round makes after a request left (the shared api layer runs for real here).
const PERMISSION_READS = ['/api/v1/me/ui-settings', '/auth/me', '/api/v1/me/capabilities', '/api/v1/workspaces', '/api/v1/projects']
// The bell's reads over every readable project; they need no open project.
const BELL_READS = ['/api/v1/ai-invoke/active-all', '/api/v1/ai-invoke/flow-activity', '/api/v1/q', '/api/v1/notifications']

beforeEach(() => {
  prepareShell()
})

describe('DesignerShell active Flow', () => {
  it('feeds the Project Explorer, the File Explorer and the Workspace when a Flow is activated, without switching tabs', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)

    // A tab shows its Flow number before the name.
    expect(tabNames(wrapper)).toEqual(['F2Canvas'])
    expect(activeTab(wrapper).text()).toBe('F2Canvas')
    expect(wrapper.findComponent(ProjectExplorer).props('activeFlowId')).toBe('p.ui.0002')
    expect(explorerRow(wrapper, 'Canvas').classes()).toContain('is-active')
    expect(explorerRow(wrapper, 'Canvas').element.closest('[data-explorer-row]')!.getAttribute('aria-current')).toBe('true')
    // The left Dock keeps showing the Project Explorer.
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-mode')).toBe('project')

    await openFileToolAsTab(wrapper)
    expect(wrapper.findComponent(DesignerFileExplorer).props('flow')).toEqual({ groupId: 'p.ui.0002', name: 'Canvas' })
    expect(fileTreeReads('p.ui.0002').length).toBeGreaterThan(0)
    expect(wrapper.find('[data-test="dfx-no-flow"]').exists()).toBe(false)
  })

  it('selects only on a single click, so the active Flow does not change', async () => {
    const wrapper = await mountDesignerShell()
    await doubleClick(wrapper, 'UI 개선')
    explorerRow(wrapper, 'Canvas').element.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 }))
    await settle()
    expect(tabNames(wrapper)).toEqual([])
    // a selection is not a work target — the Designer stays unselected.
    expect(wrapper.find('[data-test="designer-center-unselected"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="designer-center-no-flow"]').exists()).toBe(false)
    expect(wrapper.findComponent(ProjectExplorer).props('activeFlowId')).toBeNull()
  })

  it('keeps the active Flow and File context when another Project opens', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    await openFileToolAsTab(wrapper)
    expect(wrapper.findComponent(DesignerFileExplorer).props('flow')).not.toBeNull()

    useProjectStore().setCurrentProject(shellProject('q', 'Beta'))
    await settle(6)

    expect(useProjectStore().openProjectIds).toEqual(['p', 'q'])
    expect(tabNames(wrapper)).toEqual(['F2Canvas'])
    expect(activeTab(wrapper).text()).toBe('F2Canvas')
    expect(wrapper.findComponent(DesignerFileExplorer).props('flow')).toEqual({ groupId: 'p.ui.0002', name: 'Canvas' })
    expect(wrapper.findComponent(ProjectExplorer).props('projectId')).toBe('p')
    expect(wrapper.findComponent(ProjectExplorer).props('activeFlowId')).toBe('p.ui.0002')
    await doubleClick(wrapper, 'm')
    await doubleClick(wrapper, 'Beta Flow')
    // Tabs of two projects are open: each shows its project name between the number and the name.
    expect(tabNames(wrapper)).toEqual(['F2AlphaCanvas', 'F1BetaBeta Flow'])
    expect(activeTab(wrapper).text()).toBe('F1BetaBeta Flow')
    expect(wrapper.findComponent(DesignerFileExplorer).props('flow')).toEqual({ groupId: 'q.m.0001', name: 'Beta Flow' })
    expect(wrapper.findComponent(ProjectExplorer).props('projectId')).toBe('q')
    expect(wrapper.findComponent(ProjectExplorer).props('activeFlowId')).toBe('q.m.0001')
  })

  it('shows the empty states of both Explorers and reads nothing of a Project without a current Project', async () => {
    setFloating('file', false)
    const wrapper = await mountDesignerShell(null)
    // The Project Explorer's own empty state is the guide with the open-project button.
    expect(wrapper.get('[data-test="project-explorer-no-project"]').text()).toContain('프로젝트를 여세요')
    expect(wrapper.find('[data-test="project-explorer-open-project"]').exists()).toBe(true)
    // The File tool, shown as a tab of the right Dock, says there is no Flow.
    await openFileToolAsTab(wrapper)
    expect(wrapper.find('[data-test="designer-right-file-no-flow"]').exists()).toBe(true)
    // Entry reads preferences, access capabilities and the bell, but no Project work data.
    const reads = apiFake.requests.filter((request) => request.method === 'GET').map((request) => request.path)
    expect(reads.filter((path) => ![...PERMISSION_READS, ...BELL_READS].includes(path) && !/^\/api\/v1\/projects\/[^/]+\/capabilities$/.test(path))).toEqual([])
  })

  it.fails('product bug: the Window menu File row opens the File tool, which says there is no Flow', async () => {
    setFloating('file', false)
    const wrapper = await mountDesignerShell(null)
    await byTest(wrapper, 'designer-menubar').get('[data-menu="window"]').trigger('click')
    await byTest(wrapper, 'designer-menubar').get('[data-tab="file"]').trigger('click')
    await settle(6)
    expect(wrapper.find('[data-test="designer-right-file-no-flow"]').exists()).toBe(true)
  })

  it('writes the Korean word for Flow, not the English one, everywhere in the Korean Designer Body', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    expect(activeTab(wrapper).text()).toBe('F2Canvas')
    expect(byTest(wrapper, 'designer-body').text()).not.toMatch(/Flow|흐름|플로(?!우)/)
  })
})
