import { beforeEach, describe, expect, it } from 'vitest'
import { useProjectStore } from '@/features/project'
import { parseDesignerSession } from '@/features/project/designerSessionStorage'
import { apiFake } from '@testkit/network/apiFake'
import { byTest, doubleClick } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  SESSION_KEY,
  activeTabId,
  canvasReads,
  chooseFileCommand,
  enterDesigner,
  enterDesignerWithRouter,
  flowIdsOf,
  leaveDesigner,
  leftMode,
  pickFlowTab,
  pickRightTool,
  prepareDesignerSession,
  rightTool,
  rowOf,
  seedSession,
  selectedRows,
  sessionTab,
  storedSession,
  tabIds,
  treeReads,
  writesSince,
} from '@testkit/seed/features/designer/shell/designerSessionScreen'
import { settle } from '@testkit/time/settle'

const SETTINGS_ROUTES = [
  { path: '/designer', name: 'designer', component: { render: () => null } },
  { path: '/settings/me/account', name: 'settings-me-account', component: { render: () => null } },
]

beforeEach(() => {
  prepareDesignerSession()
})

describe('the Designer screen after an F5', () => {
  it('keeps the stored screen while the person visits the personal settings and comes back', async () => {
    const { wrapper, router } = await enterDesignerWithRouter({ projectId: 'p', routes: SETTINGS_ROUTES, route: '/designer' })
    await doubleClick(wrapper, 'UI 개선')
    await doubleClick(wrapper, 'Designer v0.2')
    await pickRightTool(wrapper, 'git')
    const before = storedSession()

    await byTest(wrapper, 'designer-header-user').trigger('click')
    await wrapper.get('[data-test="account-profile"]').trigger('click')
    await settle(8)
    expect(router!.currentRoute.value.name).toBe('settings-me-account')
    leaveDesigner()
    expect(storedSession()).toEqual(before)

    const back = await enterDesignerWithRouter({ routes: SETTINGS_ROUTES, route: '/designer' })
    expect(tabIds(back.wrapper)).toEqual(['p.ui.0001'])
    expect(activeTabId(back.wrapper)).toBe('p.ui.0001')
    expect(rightTool(back.wrapper)).toBe('git')
    expect(useProjectStore().currentProjectId).toBe('p')
  })

  it('brings back the tabs in order, the active Flow and the right tool, and changes nothing on the server', async () => {
    let wrapper = await enterDesigner({ projectId: 'p' })
    for (const label of ['UI 개선', 'Designer v0.2', 'Canvas', 'core', 'Engine']) await doubleClick(wrapper, label)
    await pickFlowTab(wrapper, 1)
    await pickRightTool(wrapper, 'git')
    expect([tabIds(wrapper), activeTabId(wrapper), leftMode(wrapper), rightTool(wrapper)])
      .toEqual([['p.ui.0001', 'p.ui.0002', 'p.core.0001'], 'p.ui.0002', 'project', 'git'])

    const mark = apiFake.requests.length
    wrapper = await enterDesigner()

    expect(useProjectStore().currentProjectId).toBe('p')
    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.ui.0002', 'p.core.0001'])
    expect(activeTabId(wrapper)).toBe('p.ui.0002')
    expect(leftMode(wrapper)).toBe('project')
    expect(rightTool(wrapper)).toBe('git')
    // Opening is read-only: no run start, no draft save, and the restore records no recent entry.
    expect(writesSince(mark)).toEqual([])
    expect(storedSession()).toMatchObject({ projectId: 'p', activeFlowId: 'p.ui.0002', leftMode: 'project', rightTool: 'git' })
    expect(flowIdsOf(storedSession().tabs)).toEqual(['p.ui.0001', 'p.ui.0002', 'p.core.0001'])
    // The project change that follows the restore did not clear what was restored.
    await settle(8)
    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.ui.0002', 'p.core.0001'])
  })

  it('brings back a Group opened without a Flow as selected and unfolded', async () => {
    let wrapper = await enterDesigner({ projectId: 'p' })
    await doubleClick(wrapper, 'UI 개선')
    expect(tabIds(wrapper)).toEqual([])

    wrapper = await enterDesigner()
    expect(useProjectStore().currentProjectId).toBe('p')
    expect(selectedRows(wrapper)).toEqual(['UI 개선'])
    expect(rowOf(wrapper, 'UI 개선').attributes('aria-expanded')).toBe('true')
    expect(tabIds(wrapper)).toEqual([])
    // The restore is not an opening: no recent Group entry was written for it.
    expect(useProjectStore().recentGroups).toEqual([])
  })

  it('keeps a closed Group folded and unselected after an F5, and the other open Group open', async () => {
    let wrapper = await enterDesigner({ projectId: 'p' })
    await doubleClick(wrapper, 'core')
    await doubleClick(wrapper, 'UI 개선')
    await chooseFileCommand(wrapper, 'group.close')

    wrapper = await enterDesigner()
    expect(rowOf(wrapper, 'UI 개선').attributes('aria-expanded')).toBe('false')
    expect(rowOf(wrapper, 'core').attributes('aria-expanded')).toBe('true')
    expect(selectedRows(wrapper)).toEqual([])
  })

  it('does not bring back a Flow tab that was closed', async () => {
    let wrapper = await enterDesigner({ projectId: 'p' })
    await doubleClick(wrapper, 'UI 개선')
    await doubleClick(wrapper, 'Designer v0.2')
    await doubleClick(wrapper, 'Canvas')
    await chooseFileCommand(wrapper, 'flow.close')
    expect(tabIds(wrapper)).toEqual(['p.ui.0001'])

    wrapper = await enterDesigner()
    expect(tabIds(wrapper)).toEqual(['p.ui.0001'])
    expect(activeTabId(wrapper)).toBe('p.ui.0001')
  })

  it('drops the stored screen when the Project is closed, so an F5 shows no Project', async () => {
    const wrapper = await enterDesigner({ projectId: 'p' })
    await doubleClick(wrapper, 'UI 개선')
    await chooseFileCommand(wrapper, 'project.close')
    expect(storedSession()).toBeNull()

    const entered = await enterDesigner()
    expect(leftMode(entered)).toBe('project')
    expect(useProjectStore().currentProjectId).toBeNull()
    expect(treeReads(true)).toHaveLength(0)
  })

  it('drops the stored screen when the Designer is closed, and asks its host to close it', async () => {
    const closed: string[] = []
    const wrapper = await enterDesigner({ projectId: 'p', onClose: () => { closed.push('close') } })
    await doubleClick(wrapper, 'UI 개선')
    expect(storedSession()).not.toBeNull()

    await chooseFileCommand(wrapper, 'designer.close')
    expect(closed).toEqual(['close'])
    expect(storedSession()).toBeNull()

    const entered = await enterDesigner()
    expect(leftMode(entered)).toBe('project')
    expect(useProjectStore().currentProjectId).toBeNull()
  })

  it('ignores a stored left tab the Designer does not have any more and keeps the stored right tool', async () => {
    seedSession({ tabs: [sessionTab('p.ui.0001')], activeFlowId: 'p.ui.0001', leftMode: 'file', rightTool: 'git' })
    const wrapper = await enterDesigner()

    expect(leftMode(wrapper)).toBe('project')
    expect(rightTool(wrapper)).toBe('git')
    expect(tabIds(wrapper)).toEqual(['p.ui.0001'])
    expect(storedSession()).toMatchObject({ leftMode: 'project', rightTool: 'git' })
  })

  it('restores a Flow of a final-approved Group from the complete tree', async () => {
    seedSession({ tabs: [sessionTab('p.ui.0003', 'Archived', 'module:p:ui'), sessionTab('p.ui.0001')], activeFlowId: 'p.ui.0003' })
    const wrapper = await enterDesigner()

    expect(tabIds(wrapper)).toEqual(['p.ui.0003', 'p.ui.0001'])
    expect(activeTabId(wrapper)).toBe('p.ui.0003')
    expect(treeReads(true).map((request) => request.query)).toEqual([{ include_terminal: 'true', force: 'true', include_archived: 'true' }])
  })

  it('leaves out a Flow that is gone from the tree and makes the first tab active', async () => {
    seedSession({
      tabs: [sessionTab('p.ui.0001'), sessionTab('p.ui.0099'), sessionTab('p.core.0001')],
      activeFlowId: 'p.ui.0099',
    })
    const wrapper = await enterDesigner()

    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.core.0001'])
    expect(activeTabId(wrapper)).toBe('p.ui.0001')
    expect(canvasReads('p.ui.0099')).toHaveLength(0)
    expect(flowIdsOf(storedSession().tabs)).toEqual(['p.ui.0001', 'p.core.0001'])
  })

  it('never opens a stored tab whose Flow belongs to another Project than the stored one', async () => {
    seedSession({
      tabs: [sessionTab('q.m.0001', 'Beta Flow'), sessionTab('p.ui.0001')],
      explorer: { selection: { kind: 'flow', id: 'q.m.0001' }, expandedGroupIds: ['module:q:m'] },
    })
    const wrapper = await enterDesigner()

    expect(tabIds(wrapper)).toEqual(['p.ui.0001'])
    expect(canvasReads('q.m.0001')).toHaveLength(0)
    expect(selectedRows(wrapper)).toEqual([])
  })

  it('ignores a stored screen of an unknown schema or one that cannot be read', async () => {
    sessionStorage.setItem(SESSION_KEY, '{not json')
    await enterDesigner()
    expect(useProjectStore().currentProjectId).toBeNull()

    seedSession({ v: 3 })
    const entered = await enterDesigner()
    expect(leftMode(entered)).toBe('project')
    expect(useProjectStore().currentProjectId).toBeNull()
    expect(treeReads(true)).toHaveLength(0)
    expect(parseDesignerSession(JSON.stringify({ v: 1, projectId: 'p' }))).toBeNull()
  })
})
