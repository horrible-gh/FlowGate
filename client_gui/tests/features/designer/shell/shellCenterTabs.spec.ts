import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { DesignerFileExplorer, ProjectExplorer } from '@/features/designer'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import {
  PROJECT_TREES,
  byTest,
  doubleClick,
  explorerRow,
  groupNode,
  mountDesignerShell,
  shellProject,
  tabNames,
} from '@testkit/seed/features/designer/shell/designerShellScreen'
import { fileTreeReads, openFileToolAsTab, prepareShell, selectRightTab } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { settle } from '@testkit/time/settle'

const TREES = {
  p: [...PROJECT_TREES.p, groupNode({ id: 'p.ui.0003', parent_id: 'module:p:ui', node_type: 'group', label: 'Minimap', number: '0003' })],
  q: PROJECT_TREES.q.slice(0, 2),
}

beforeEach(() => {
  prepareShell({ trees: TREES })
})

/** Expands the module once, then activates the given Flows in order. */
async function activate(wrapper: VueWrapper, ...flows: string[]) {
  const hasCanvasRow = wrapper
    .findAll('[data-explorer-row]')
    .some((row) => row.find('[data-test="project-explorer-label"]').text() === 'Canvas')
  if (!hasCanvasRow) await doubleClick(wrapper, 'UI 개선')
  for (const flow of flows) await doubleClick(wrapper, flow)
}

const tabIds = (wrapper: VueWrapper) => wrapper.findAll('[data-test="designer-flow-tab"]').map((item) => item.attributes('data-flow-id'))
const tab = (wrapper: VueWrapper, flowId: string) => wrapper.get(`[data-test="designer-flow-tab"][data-flow-id="${flowId}"]`)
const activeTabId = (wrapper: VueWrapper) =>
  wrapper
    .findAll('[data-test="designer-flow-tab"]')
    .find((item) => item.get('[role="tab"]').attributes('aria-selected') === 'true')
    ?.attributes('data-flow-id') ?? null
const projectActive = (wrapper: VueWrapper) => wrapper.findComponent(ProjectExplorer).props('activeFlowId')
const fileFlow = (wrapper: VueWrapper) => wrapper.findComponent(DesignerFileExplorer).props('flow')

async function closeTab(wrapper: VueWrapper, flowId: string) {
  await tab(wrapper, flowId).get('[data-test="designer-flow-tab-close"]').trigger('click')
  await settle(6)
}

describe('DesignerShell with the Designer Center: opening Flows', () => {
  it('opens two tabs with the second active when two Flows are activated, and the Canvas shows its server Graph', async () => {
    const wrapper = await mountDesignerShell()
    await activate(wrapper, 'Designer v0.2', 'Canvas')

    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.ui.0002'])
    // A tab shows its Flow number before the name.
    expect(tabNames(wrapper)).toEqual(['F1Designer v0.2', 'F2Canvas'])
    expect(activeTabId(wrapper)).toBe('p.ui.0002')
    expect(projectActive(wrapper)).toBe('p.ui.0002')

    const canvas = byTest(wrapper, 'designer-canvas')
    expect(canvas.attributes('data-flow-id')).toBe('p.ui.0002')
    const nodes = wrapper.findAll('[data-test="designer-canvas-node"]')
    expect(nodes.length).toBeGreaterThan(0)
    // real Flow Nodes from the canvas read, no sample badge and no ownership badge.
    expect(nodes.map((node) => node.attributes('data-node-id'))).toEqual(['doc:p.ui.0002.0001-R', 'doc:p.ui.0002.0002-N'])
    expect(wrapper.find('[data-test="designer-canvas-sample"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-canvas-ownership"]').exists()).toBe(false)
    expect(canvas.text()).not.toContain('담당')
    expect(apiFake.requests.some((request) => request.method === 'GET' && request.path === '/api/v1/flows/p.ui.0002/canvas')).toBe(true)
  })

  it('keeps two tabs and activates the first when an open Flow is double-clicked again', async () => {
    const wrapper = await mountDesignerShell()
    await activate(wrapper, 'Designer v0.2', 'Canvas')
    await doubleClick(wrapper, 'Designer v0.2')

    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.ui.0002'])
    expect(activeTabId(wrapper)).toBe('p.ui.0001')
    expect(projectActive(wrapper)).toBe('p.ui.0001')
    expect(byTest(wrapper, 'designer-canvas').attributes('data-flow-id')).toBe('p.ui.0001')
  })
})

describe('DesignerShell with the Designer Center: Explorers follow the active tab', () => {
  it('moves the Project Explorer mark and the File Explorer target to the Flow of a clicked tab', async () => {
    const wrapper = await mountDesignerShell()
    await activate(wrapper, 'Designer v0.2', 'Canvas')
    await openFileToolAsTab(wrapper)
    await selectRightTab(wrapper, '대화')
    expect(fileFlow(wrapper)).toEqual({ groupId: 'p.ui.0002', name: 'Canvas' })

    await tab(wrapper, 'p.ui.0001').get('[role="tab"]').trigger('click')
    await settle(6)

    expect(activeTabId(wrapper)).toBe('p.ui.0001')
    expect(projectActive(wrapper)).toBe('p.ui.0001')
    expect(explorerRow(wrapper, 'Designer v0.2').classes()).toContain('is-active')
    expect(explorerRow(wrapper, 'Canvas').classes()).not.toContain('is-active')
    expect(fileFlow(wrapper)).toEqual({ groupId: 'p.ui.0001', name: 'Designer v0.2' })
    expect(fileTreeReads('p.ui.0001').length).toBeGreaterThan(0)
    // The left Dock keeps showing the Project Explorer.
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-mode')).toBe('project')
  })

  it('keeps the same Flow reference when another tab closes, so the File Explorer does not reload', async () => {
    const wrapper = await mountDesignerShell()
    await activate(wrapper, 'Designer v0.2', 'Canvas', 'Minimap')
    await openFileToolAsTab(wrapper)
    await selectRightTab(wrapper, '대화')
    await tab(wrapper, 'p.ui.0002').get('[role="tab"]').trigger('click')
    await settle(6)
    const flowRef = fileFlow(wrapper)
    const reads = fileTreeReads('p.ui.0002').length
    expect(reads).toBeGreaterThan(0)

    await closeTab(wrapper, 'p.ui.0003')
    await closeTab(wrapper, 'p.ui.0001')

    expect(tabIds(wrapper)).toEqual(['p.ui.0002'])
    expect(fileFlow(wrapper)).toBe(flowRef)
    expect(fileTreeReads('p.ui.0002')).toHaveLength(reads)
  })

  it('falls back to the right neighbour, else the left, when the active tab closes, and the Explorers match', async () => {
    const wrapper = await mountDesignerShell()
    await activate(wrapper, 'Designer v0.2', 'Canvas', 'Minimap')
    await openFileToolAsTab(wrapper)
    await selectRightTab(wrapper, '대화')
    await tab(wrapper, 'p.ui.0002').get('[role="tab"]').trigger('click')
    await settle(6)

    await closeTab(wrapper, 'p.ui.0002')
    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.ui.0003'])
    expect(activeTabId(wrapper)).toBe('p.ui.0003')
    expect(projectActive(wrapper)).toBe('p.ui.0003')
    expect(fileFlow(wrapper)).toEqual({ groupId: 'p.ui.0003', name: 'Minimap' })

    await closeTab(wrapper, 'p.ui.0003')
    expect(activeTabId(wrapper)).toBe('p.ui.0001')
    expect(projectActive(wrapper)).toBe('p.ui.0001')
    expect(fileFlow(wrapper)).toEqual({ groupId: 'p.ui.0001', name: 'Designer v0.2' })
  })

  it('leaves no active Flow when the last tab closes: empty Center, File tool without a Flow, no Project mark', async () => {
    const wrapper = await mountDesignerShell()
    await activate(wrapper, 'Canvas')
    await openFileToolAsTab(wrapper)
    await closeTab(wrapper, 'p.ui.0002')

    expect(tabIds(wrapper)).toEqual([])
    // no open Flow is no work target — the empty Center frame, no guidance text.
    expect(wrapper.find('[data-test="designer-center-unselected"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="designer-center-no-flow"]').exists()).toBe(false)
    expect(byTest(wrapper, 'designer-workspace').text()).toBe('')
    expect(projectActive(wrapper)).toBeNull()
    expect(explorerRow(wrapper, 'Canvas').classes()).not.toContain('is-active')
    // With no Flow the File tool says so instead of making its Explorer.
    expect(wrapper.findComponent(DesignerFileExplorer).exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-right-file-no-flow"]').exists()).toBe(true)
  })

  it('keeps the active project tabs on a second project opening, and clears both Explorers when the first project closes', async () => {
    const wrapper = await mountDesignerShell()
    await activate(wrapper, 'Designer v0.2', 'Canvas')
    await openFileToolAsTab(wrapper)

    const projects = useProjectStore()
    projects.setCurrentProject(shellProject('q', 'Beta'))
    await settle(6)

    // The active tab remains the work target when another project is opened.
    expect(projects.openProjectIds).toEqual(['p', 'q'])
    expect(projects.currentProjectId).toBe('p')
    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.ui.0002'])
    expect(fileFlow(wrapper)).toEqual({ groupId: 'p.ui.0002', name: 'Canvas' })

    projects.closeProject('p')
    await settle(6)

    expect(tabIds(wrapper)).toEqual([])
    expect(wrapper.find('[data-test="designer-canvas"]').exists()).toBe(false)
    // the new Project starts without a work target — empty Center frame.
    expect(wrapper.find('[data-test="designer-center-unselected"]').exists()).toBe(true)
    expect(wrapper.findComponent(DesignerFileExplorer).exists()).toBe(false)
    expect(projectActive(wrapper)).toBeNull()
    expect(wrapper.findComponent(ProjectExplorer).props('projectId')).toBe('q')
  })
})

describe('DesignerShell with the Designer Center: Korean wording', () => {
  it('writes the Korean word for Flow, not the English one, everywhere in the Korean Designer Body with tabs and the Canvas open', async () => {
    const wrapper = await mountDesignerShell()
    await activate(wrapper, 'Designer v0.2', 'Canvas')
    await settle()
    const shell = byTest(wrapper, 'designer-body')
    const labels = [...shell.element.querySelectorAll('[aria-label], [title]')].flatMap((element) => [
      element.getAttribute('aria-label') ?? '',
      element.getAttribute('title') ?? '',
    ])
    // Tab names are user data (group labels), not UI wording.
    const userNames = ['Designer v0.2', 'Canvas']
    const strip = (text: string) => userNames.reduce((result, name) => result.split(name).join(''), text)
    expect(strip(shell.text())).not.toMatch(/Flow|흐름|플로(?!우)/)
    for (const label of labels) expect(strip(label)).not.toMatch(/Flow|흐름|플로(?!우)/)
  })
})
