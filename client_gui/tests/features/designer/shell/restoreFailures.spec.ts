import { beforeEach, describe, expect, it } from 'vitest'
import { useProjectStore } from '@/features/project'
import { forbidden, serverError } from '@testkit/network/httpErrors'
import { byTest } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  SESSION_KEY,
  activeTabId,
  canvasReads,
  enterDesigner,
  flowIdsOf,
  leftMode,
  prepareDesignerSession,
  rowOf,
  seedSession,
  sessionTab,
  storedSession,
  tabIds,
  treeReads,
  type SessionServer,
} from '@testkit/seed/features/designer/shell/designerSessionScreen'
import { settle } from '@testkit/time/settle'

// A failure that passes is answered here with a server error (500): the shared api layer runs for real and tries a network
// error or a 503 again on its own, with real waiting between the tries.
let server: SessionServer

beforeEach(() => {
  server = prepareDesignerSession()
})

describe('restoring the Designer screen when a read fails', () => {
  it('closes a tab whose Graph read is refused (403) and leaves it out of the stored screen', async () => {
    server.onCanvas = (flowId) => (flowId === 'p.core.0001' ? forbidden() : undefined)
    seedSession({ tabs: [sessionTab('p.ui.0001'), sessionTab('p.core.0001')], activeFlowId: 'p.ui.0001' })
    const wrapper = await enterDesigner()

    expect(tabIds(wrapper)).toEqual(['p.ui.0001'])
    expect(wrapper.find('[data-test="designer-canvas-retry"]').exists()).toBe(false)
    expect(flowIdsOf(storedSession().tabs)).toEqual(['p.ui.0001'])
  })

  it('leaves no Project and drops the stored screen when the tree read is refused (403)', async () => {
    server.onTree = (projectId) => (projectId === 'p' ? forbidden() : undefined)
    seedSession({
      tabs: [sessionTab('p.ui.0001')],
      explorer: { selection: { kind: 'group', id: 'module:p:ui' }, expandedGroupIds: ['module:p:ui'] },
    })
    const wrapper = await enterDesigner()

    expect(leftMode(wrapper)).toBe('project')
    expect(useProjectStore().currentProjectId).toBeNull()
    expect(storedSession()).toBeNull()
    expect(tabIds(wrapper)).toEqual([])
    expect(canvasReads('p.ui.0001')).toHaveLength(0)
  })

  it('keeps the stored screen when the tree read fails for now, and the Explorer\'s successful retry restores it', async () => {
    let failing = true
    server.onTree = () => (failing ? serverError() : undefined)
    seedSession({
      tabs: [sessionTab('p.ui.0001'), sessionTab('p.ui.0002')],
      activeFlowId: 'p.ui.0002',
      explorer: { selection: null, expandedGroupIds: ['module:p:core'] },
    })
    const before = sessionStorage.getItem(SESSION_KEY)
    const wrapper = await enterDesigner()
    expect(useProjectStore().currentProjectId).toBe('p')
    expect(tabIds(wrapper)).toEqual([])
    expect(sessionStorage.getItem(SESSION_KEY)).toBe(before)

    failing = false
    await byTest(wrapper, 'project-explorer-retry').trigger('click')
    await settle(8)
    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.ui.0002'])
    expect(activeTabId(wrapper)).toBe('p.ui.0002')
    expect(rowOf(wrapper, 'core').attributes('aria-expanded')).toBe('true')
    expect(storedSession().pending).toBeUndefined()
  })

  it('keeps a tab with its retry when its Graph read fails for now, and the retry recovers it', async () => {
    let failing = true
    server.onCanvas = (flowId) => (failing && flowId === 'p.ui.0001' ? serverError() : undefined)
    seedSession({ tabs: [sessionTab('p.ui.0001')], activeFlowId: 'p.ui.0001' })
    const wrapper = await enterDesigner()

    expect(tabIds(wrapper)).toEqual(['p.ui.0001'])
    expect(wrapper.find('[data-test="designer-canvas-retry"]').exists()).toBe(true)
    expect(flowIdsOf(storedSession().tabs)).toEqual(['p.ui.0001'])

    failing = false
    await byTest(wrapper, 'designer-canvas-retry').trigger('click')
    await settle(8)
    expect(wrapper.find('[data-test="designer-canvas-retry"]').exists()).toBe(false)
    expect(tabIds(wrapper)).toEqual(['p.ui.0001'])
  })

  it('shows the failure of only the complete tree with its own retry, and that retry restores', async () => {
    let failing = true
    server.onTree = (projectId, query) => (projectId === 'p' && query.include_terminal === 'true' && failing ? serverError() : undefined)
    seedSession({ tabs: [sessionTab('p.ui.0003', 'Archived', 'module:p:ui'), sessionTab('p.ui.0001')], activeFlowId: 'p.ui.0003' })
    const before = sessionStorage.getItem(SESSION_KEY)
    const wrapper = await enterDesigner()

    expect(tabIds(wrapper)).toEqual([])
    expect(wrapper.find('[data-test="project-explorer-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="project-explorer-refresh-error"]').exists()).toBe(true)
    expect(byTest(wrapper, 'project-explorer-refresh').attributes('disabled')).toBeUndefined()
    expect(sessionStorage.getItem(SESSION_KEY)).toBe(before)

    failing = false
    const reads = treeReads(true).length
    await byTest(wrapper, 'project-explorer-refresh-retry').trigger('click')
    await settle(8)
    expect(treeReads(true)).toHaveLength(reads + 1)
    expect(tabIds(wrapper)).toEqual(['p.ui.0003', 'p.ui.0001'])
    expect(activeTabId(wrapper)).toBe('p.ui.0003')
    expect(wrapper.find('[data-test="project-explorer-refresh-error"]').exists()).toBe(false)
    expect(storedSession().pending).toBeUndefined()
  })
})
