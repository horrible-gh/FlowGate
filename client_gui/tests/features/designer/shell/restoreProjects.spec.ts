import { beforeEach, describe, expect, it } from 'vitest'
import { useProjectStore } from '@/features/project'
import { forbidden, serverError } from '@testkit/network/httpErrors'
import { doubleClick } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  SESSION_KEY,
  activeTabId,
  enterDesigner,
  flowIdsOf,
  prepareDesignerSession,
  seedSession,
  sessionTab,
  storedSession,
  tabIds,
  treeReads,
  type SessionServer,
} from '@testkit/seed/features/designer/shell/designerSessionScreen'

let server: SessionServer

/** Alpha and Beta open in this browser tab, one tab of each, Beta's Flow active. */
function seedTwoProjects(): void {
  seedSession({
    projectId: 'q',
    projects: [
      { projectId: 'p', expandedGroupIds: ['module:p:ui'] },
      { projectId: 'q', expandedGroupIds: [] },
    ],
    tabs: [sessionTab('p.ui.0001'), sessionTab('q.m.0001', 'Beta Flow', null, 'q')],
    activeFlowId: 'q.m.0001',
  })
}

beforeEach(() => {
  server = prepareDesignerSession()
})

describe('restoring a Designer with several open Projects', () => {
  it('brings back every open Project with its tabs, the active Flow\'s Project current', async () => {
    seedTwoProjects()
    const wrapper = await enterDesigner()

    expect(useProjectStore().currentProjectId).toBe('q')
    expect(useProjectStore().openProjectIds).toEqual(['p', 'q'])
    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'q.m.0001'])
    expect(activeTabId(wrapper)).toBe('q.m.0001')
    expect(treeReads(true).map((request) => request.path).sort())
      .toEqual(['/api/v1/projects/p/groups/tree', '/api/v1/projects/q/groups/tree'])
  })

  it('leaves out an open Project whose tree is refused (403) with its tabs and keeps the others', async () => {
    server.onTree = (projectId) => (projectId === 'p' ? forbidden() : undefined)
    seedTwoProjects()
    const wrapper = await enterDesigner()

    expect(tabIds(wrapper)).toEqual(['q.m.0001'])
    expect(useProjectStore().openProjectIds).toEqual(['q'])
    expect(storedSession().projects.map((project: { projectId: string }) => project.projectId)).toEqual(['q'])
    expect(flowIdsOf(storedSession().tabs)).toEqual(['q.m.0001'])
  })

  it('opens the tabs of an open Project whose tree fails for now without checking them', async () => {
    server.onTree = (projectId) => (projectId === 'p' ? serverError() : undefined)
    seedTwoProjects()
    const wrapper = await enterDesigner()

    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'q.m.0001'])
    expect(flowIdsOf(storedSession().tabs)).toEqual(['p.ui.0001', 'q.m.0001'])
  })

  it('restores the shared copy of the screen in a browser tab that has none of its own', async () => {
    seedTwoProjects()
    localStorage.setItem(SESSION_KEY, sessionStorage.getItem(SESSION_KEY)!)
    sessionStorage.clear()
    const wrapper = await enterDesigner()

    expect(useProjectStore().currentProjectId).toBe('q')
    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'q.m.0001'])
  })
})

describe('browser tabs and the Project a Designer is entered with', () => {
  it('restores in each browser tab its own Project from its own stored screen', async () => {
    let wrapper = await enterDesigner({ projectId: 'p' })
    await doubleClick(wrapper, 'UI 개선')
    await doubleClick(wrapper, 'Designer v0.2')
    const screenOfP = sessionStorage.getItem(SESSION_KEY)

    sessionStorage.clear() // the second browser tab starts with an empty storage of its own
    wrapper = await enterDesigner({ projectId: 'q' })
    await doubleClick(wrapper, 'm')
    await doubleClick(wrapper, 'Beta Flow')
    const screenOfQ = sessionStorage.getItem(SESSION_KEY)

    sessionStorage.setItem(SESSION_KEY, screenOfP!)
    wrapper = await enterDesigner()
    expect([useProjectStore().currentProjectId, tabIds(wrapper)]).toEqual(['p', ['p.ui.0001']])

    sessionStorage.setItem(SESSION_KEY, screenOfQ!)
    wrapper = await enterDesigner()
    expect([useProjectStore().currentProjectId, tabIds(wrapper)]).toEqual(['q', ['q.m.0001']])
  })

  it('does not restore when another Project is already current, and replaces the stored screen', async () => {
    seedSession({ tabs: [sessionTab('p.ui.0001')], activeFlowId: 'p.ui.0001' })
    const wrapper = await enterDesigner({ projectId: 'q' })

    expect(tabIds(wrapper)).toEqual([])
    expect(storedSession()).toMatchObject({ projectId: 'q', tabs: [] })
  })
})
