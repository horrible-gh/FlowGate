import { beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { clearStoredAuth } from '@/core/auth/logout'
import { useProjectStore } from '@/features/project'
import type { Reply } from '@testkit/network/apiFake'
import { forbidden, serverError } from '@testkit/network/httpErrors'
import { doubleClick, shellProject } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  activeTabId,
  chooseFileCommand,
  clickRow,
  enterDesigner,
  flowIdsOf,
  leftMode,
  pickRightTool,
  prepareDesignerSession,
  rightTool,
  rowOf,
  seedSession,
  selectedRows,
  sessionTab,
  sessionTreeReply,
  storedSession,
  tabIds,
  treeReads,
  type SessionServer,
} from '@testkit/seed/features/designer/shell/designerSessionScreen'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

let server: SessionServer

/** Make the read of the complete tree of Alpha (the restore's read) wait until the test answers it. */
function holdCompleteTree() {
  const gate = deferred<Reply>()
  server.onTree = (projectId, query) => (projectId === 'p' && query.include_terminal === 'true' ? { kind: 'hold', gate } : undefined)
  return gate
}

beforeEach(() => {
  server = prepareDesignerSession()
})

describe('a restore that is still waiting for the tree', () => {
  it.each(['success', '403', 'transient'] as const)('ignores a late %s answer once the person has moved to another Project', async (late) => {
    const gate = holdCompleteTree()
    seedSession({
      tabs: [sessionTab('p.ui.0001')],
      activeFlowId: 'p.ui.0001',
      explorer: { selection: { kind: 'group', id: 'module:p:ui' }, expandedGroupIds: ['module:p:ui'] },
      rightTool: 'git',
    })
    const wrapper = await enterDesigner()
    useProjectStore().setCurrentProject(shellProject('q', 'Beta'))
    await settle(8)
    expect(storedSession().projectId).toBe('q')

    gate.resolve(late === 'success' ? sessionTreeReply('p', true) : late === '403' ? forbidden() : serverError())
    await settle(8)
    // A later read of Alpha's tree (the one a waiting restore would try again on) does not start it again.
    if (late === 'transient') {
      await useProjectStore().fetchGroupTree('p', { force: true })
      await settle(8)
    }

    expect(useProjectStore().currentProjectId).toBe('q')
    expect(tabIds(wrapper)).toEqual([])
    expect(selectedRows(wrapper)).toEqual([])
    expect([leftMode(wrapper), rightTool(wrapper)]).toEqual(['project', 'conversation'])
    expect(storedSession()).toMatchObject({ projectId: 'q', tabs: [] })
    expect(storedSession().pending).toBeUndefined()
    expect(treeReads(true).filter((request) => request.path.includes('/projects/p/'))).toHaveLength(1)
  })

  it.each(['project.close', 'designer.close'])('never brings the stored screen back after %s, not by the late answer nor by an F5', async (command) => {
    const gate = holdCompleteTree()
    seedSession({ tabs: [sessionTab('p.ui.0001')], activeFlowId: 'p.ui.0001' })
    const wrapper = await enterDesigner()
    await chooseFileCommand(wrapper, command)
    expect(storedSession()).toBeNull()

    gate.resolve(sessionTreeReply('p', true))
    await settle(8)
    expect(storedSession()).toBeNull()

    await enterDesigner()
    expect(useProjectStore().currentProjectId).toBeNull()
  })

  it('never brings the stored screen back when the Project is closed while the restore waits for the Explorer\'s retry', async () => {
    let failing = true
    server.onTree = () => (failing ? serverError() : undefined)
    seedSession({ tabs: [sessionTab('p.ui.0001')] })
    const wrapper = await enterDesigner()
    expect(useProjectStore().currentProjectId).toBe('p')

    await chooseFileCommand(wrapper, 'project.close')
    failing = false
    await useProjectStore().fetchGroupTree('p', { force: true })
    await settle(8)
    expect(storedSession()).toBeNull()
    expect(tabIds(wrapper)).toEqual([])

    await enterDesigner()
    expect(useProjectStore().currentProjectId).toBeNull()
  })

  it('keeps what the person does while it waits: their Flow stays active, the restored tabs follow without duplicates', async () => {
    const gate = holdCompleteTree()
    seedSession({
      tabs: [sessionTab('p.ui.0001'), sessionTab('p.ui.0002'), sessionTab('p.core.0001')],
      activeFlowId: 'p.core.0001',
      explorer: { selection: { kind: 'group', id: 'module:p:core' }, expandedGroupIds: ['module:p:core'] },
      rightTool: 'git',
    })
    const wrapper = await enterDesigner()
    await doubleClick(wrapper, 'UI 개선')
    await doubleClick(wrapper, 'Canvas')
    // Saved from the person's first change on, with the items the restore has not confirmed kept as pending.
    expect(flowIdsOf(storedSession().tabs)).toEqual(['p.ui.0002'])
    expect(flowIdsOf(storedSession().pending.tabs)).toEqual(['p.ui.0001', 'p.ui.0002', 'p.core.0001'])

    gate.resolve(sessionTreeReply('p', true))
    await settle(8)
    expect(tabIds(wrapper)).toEqual(['p.ui.0002', 'p.ui.0001', 'p.core.0001'])
    expect(activeTabId(wrapper)).toBe('p.ui.0002')
    expect(leftMode(wrapper)).toBe('project')
    // Not changed by the person: the right tool comes back.
    expect(rightTool(wrapper)).toBe('git')
    expect(storedSession()).toMatchObject({ activeFlowId: 'p.ui.0002', leftMode: 'project', rightTool: 'git' })
    expect(flowIdsOf(storedSession().tabs)).toEqual(['p.ui.0002', 'p.ui.0001', 'p.core.0001'])
    expect(storedSession().pending).toBeUndefined()
  })

  it('does not touch the stored screen when a Flow\'s Graph read is refused late, after its Project was closed', async () => {
    const graph = deferred<Reply>()
    server.onCanvas = (flowId) => (flowId === 'p.core.0001' ? { kind: 'hold', gate: graph } : undefined)
    seedSession({ tabs: [sessionTab('p.ui.0001'), sessionTab('p.core.0001')], activeFlowId: 'p.ui.0001' })
    const wrapper = await enterDesigner()
    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.core.0001'])

    await chooseFileCommand(wrapper, 'project.close')
    expect(tabIds(wrapper)).toEqual([])
    expect(storedSession()).toBeNull()

    graph.resolve(forbidden())
    await settle(8)
    expect(tabIds(wrapper)).toEqual([])
    expect(storedSession()).toBeNull()
  })

  it('changes nothing and writes no stored screen when the person logs out while the restore waits', async () => {
    const gate = holdCompleteTree()
    seedSession({ tabs: [sessionTab('p.ui.0001')] })
    const wrapper = await enterDesigner()

    clearStoredAuth('test')
    setCurrentUser(null)
    gate.resolve(sessionTreeReply('p', true))
    await settle(8)
    expect(tabIds(wrapper)).toEqual([])
    expect(storedSession()).toBeNull()
  })
})

describe('what the person changed while the restore waited', () => {
  it.each(['answer', 'f5'] as const)('does not open a Flow the person closed meanwhile again, on the late %s', async (when) => {
    const gate = holdCompleteTree()
    seedSession({ tabs: [sessionTab('p.ui.0001'), sessionTab('p.ui.0002')], activeFlowId: 'p.ui.0002' })
    let wrapper = await enterDesigner()
    await doubleClick(wrapper, 'UI 개선')
    await doubleClick(wrapper, 'Canvas')
    await chooseFileCommand(wrapper, 'flow.close')
    expect(tabIds(wrapper)).toEqual([])
    expect(flowIdsOf(storedSession().pending.tabs)).toEqual(['p.ui.0001'])

    if (when === 'answer') {
      gate.resolve(sessionTreeReply('p', true))
      await settle(8)
    } else {
      server.onTree = null
      wrapper = await enterDesigner()
      gate.resolve(sessionTreeReply('p', true))
      await settle(8)
    }
    expect(tabIds(wrapper)).toEqual(['p.ui.0001'])
    expect(flowIdsOf(storedSession().tabs)).toEqual(['p.ui.0001'])
    expect(storedSession().pending).toBeUndefined()
  })

  it('keeps the active Flow and the right tool it has not restored yet, for the next F5, after the first change', async () => {
    const gate = holdCompleteTree()
    seedSession({ tabs: [sessionTab('p.ui.0001'), sessionTab('p.ui.0002')], activeFlowId: 'p.ui.0002', rightTool: 'git' })
    let wrapper = await enterDesigner()
    await clickRow(wrapper, 'core')
    expect(storedSession()).toMatchObject({
      activeFlowId: null,
      rightTool: 'conversation',
      explorer: { selection: { kind: 'group', id: 'module:p:core' } },
      pending: { activeFlowId: 'p.ui.0002', leftMode: 'project', rightTool: 'git' },
    })

    server.onTree = null
    wrapper = await enterDesigner()
    gate.resolve(sessionTreeReply('p', true))
    await settle(8)
    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.ui.0002'])
    expect(activeTabId(wrapper)).toBe('p.ui.0002')
    expect([leftMode(wrapper), rightTool(wrapper)]).toEqual(['project', 'git'])
    expect(storedSession()).toMatchObject({
      activeFlowId: 'p.ui.0002',
      rightTool: 'git',
      explorer: { selection: { kind: 'group', id: 'module:p:core' } },
    })
    expect(storedSession().pending).toBeUndefined()
  })

  it('keeps a right tool the person changed and changed back: Conversation is not replaced by the stored Git', async () => {
    const gate = holdCompleteTree()
    seedSession({ tabs: [sessionTab('p.core.0001')], activeFlowId: 'p.core.0001', rightTool: 'git' })
    const wrapper = await enterDesigner()
    await doubleClick(wrapper, 'UI 개선')
    await doubleClick(wrapper, 'Designer v0.2')
    await pickRightTool(wrapper, 'palette')
    await pickRightTool(wrapper, 'conversation')
    expect(rightTool(wrapper)).toBe('conversation')
    expect(storedSession().pending.rightTool).toBeUndefined()

    gate.resolve(sessionTreeReply('p', true))
    await settle(8)
    expect(rightTool(wrapper)).toBe('conversation')
    expect(tabIds(wrapper)).toEqual(['p.ui.0001', 'p.core.0001'])
    expect(activeTabId(wrapper)).toBe('p.ui.0001')
    expect(storedSession().rightTool).toBe('conversation')
  })

  it('keeps a Group folded over its selected Flow folded after an F5', async () => {
    let wrapper = await enterDesigner({ projectId: 'p' })
    await doubleClick(wrapper, 'UI 개선')
    await clickRow(wrapper, 'Designer v0.2')
    await rowOf(wrapper, 'UI 개선').get('[data-test="project-explorer-caret"]').trigger('click')
    await settle(8)
    expect(storedSession().explorer).toEqual({ selection: { kind: 'flow', id: 'p.ui.0001' }, expandedGroupIds: [] })

    wrapper = await enterDesigner()
    expect(rowOf(wrapper, 'UI 개선').attributes('aria-expanded')).toBe('false')
    expect(storedSession().explorer).toEqual({ selection: { kind: 'flow', id: 'p.ui.0001' }, expandedGroupIds: [] })
  })
})
