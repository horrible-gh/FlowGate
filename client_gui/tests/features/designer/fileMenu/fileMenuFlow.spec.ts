// The Flow entries of the Designer File menu on the real Shell: Open, Close, Recent and New with its create dialog.
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { useProjectStore } from '@/features/project'
import {
  chooseCommand, chooseRecent, click, clickIn, dialog, dialogIds, disabledCommands, doubleClick, expectUnselected, explorerRow,
  flowTabIds, flush, leftDock, mountShell, openRecent, posted, recentEntries, rowLabels, serveFileMenu, serveFlowCreate,
  treeReads, typeIn, type FileMenuServer,
} from '@testkit/seed/features/designer/fileMenu/fileMenuShell'

let server: FileMenuServer

beforeEach(() => { server = serveFileMenu() })

describe('File menu Flow commands', () => {
  it('lists the Flows under their Groups on Open and opens the chosen one like a double click', async () => {
    const w = await mountShell()
    await chooseCommand(w, 'flow.open')
    expect(dialog('[data-test="designer-open-dialog"]').getAttribute('data-kind')).toBe('flow')
    expect([...document.querySelectorAll('[data-test="designer-open-group"]')].map((group) => group.textContent?.trim())).toEqual(['UI 개선', 'core'])
    expect(dialogIds('[data-test="designer-open-item"]')).toEqual(['p.ui.0001', 'p.ui.0002', 'p.core.0001'])

    await typeIn('[data-test="designer-open-search"]', 'canv')
    expect(dialogIds('[data-test="designer-open-item"]')).toEqual(['p.ui.0002'])

    await clickIn('[data-test="designer-open-item"][data-id="p.ui.0002"]')
    expect(document.querySelector('[data-test="designer-open-dialog"]')).toBeNull()
    expect(flowTabIds(w)).toEqual(['p.ui.0002'])
    expect(leftDock(w).attributes('data-unselected')).toBe('false')
    expect(w.find('[data-test="designer-canvas"]').exists()).toBe(true)
    // The Explorer shows the opened Flow: its Group unfolded, the row selected and active.
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2', 'Canvas', 'core'])
    expect(explorerRow(w, 'Canvas').attributes('aria-selected')).toBe('true')
    expect(explorerRow(w, 'Canvas').attributes('aria-current')).toBe('true')
    expect(recentEntries(await openRecent(w, 'flow'))).toEqual([['p.ui.0002', 'Canvas']])
    expect(recentEntries(await openRecent(w, 'group'))).toEqual([['module:p:ui', 'UI 개선']])
  })

  it('closes the active tab on Close and opens it again from Recent', async () => {
    const w = await mountShell()
    await doubleClick(w, 'UI 개선')
    await doubleClick(w, 'Designer v0.2')
    await doubleClick(w, 'Canvas')
    expect(flowTabIds(w)).toEqual(['p.ui.0001', 'p.ui.0002'])
    expect(recentEntries(await openRecent(w, 'flow'))).toEqual([['p.ui.0002', 'Canvas'], ['p.ui.0001', 'Designer v0.2']])

    await chooseCommand(w, 'flow.close')
    expect(flowTabIds(w)).toEqual(['p.ui.0001'])
    await chooseCommand(w, 'flow.close')
    expectUnselected(w)
    expect(await disabledCommands(w)).toEqual(['group.close', 'flow.close'])

    await chooseRecent(w, 'flow', 'p.ui.0002')
    expect(flowTabIds(w)).toEqual(['p.ui.0002'])
    expect(explorerRow(w, 'Canvas').attributes('aria-current')).toBe('true')
    expect(leftDock(w).attributes('data-unselected')).toBe('false')
  })

  it('shows the Flows of the current Project only under Recent', async () => {
    const w = await mountShell()
    useProjectStore().recordRecentFlow({ id: 'q.m.0001', name: 'Beta Flow', projectId: 'q', groupId: 'module:q:m' })
    expect(recentEntries(await openRecent(w, 'flow'))).toEqual([])
    expect(w.get('[data-test="designer-menu-subpop"][data-sub="recent-flow"] [data-test="designer-menu-recent-empty"]').text()).toBe('최근 항목 없음')
  })

  it('creates the Flow under the chosen Group on New, re-reads the tree and opens it', async () => {
    serveFlowCreate(server)
    const w = await mountShell()
    await click(w, 'core')
    const treeReadsBefore = treeReads()

    await chooseCommand(w, 'flow.new')
    const select = dialog('[data-test="designer-flow-create-group"]') as HTMLSelectElement
    expect([...select.options].map((option) => [option.value, option.text])).toEqual([['module:p:ui', 'UI 개선'], ['module:p:core', 'core']])
    // The Group chosen in the Explorer is preselected.
    expect(select.value).toBe('module:p:core')

    // The title now starts localized; clear it to exercise the required-title guard.
    const title = dialog('[data-test="designer-flow-create-title"]') as HTMLInputElement
    expect(title.value).toBe('새 플로우')
    await typeIn('[data-test="designer-flow-create-title"]', '')
    await clickIn('[data-test="designer-flow-create-submit"]')
    expect(posted('/api/v1/groups')).toEqual([])
    await typeIn('[data-test="designer-flow-create-title"]', 'Scheduler')
    await clickIn('[data-test="designer-flow-create-submit"]')
    await flush()
    // The desktop New Flow asks the server for the Flow's requirement start card in the same create.
    expect(posted('/api/v1/groups')).toEqual([{
      project_id: 'p', title: 'Scheduler', module: 'core', parent_id: null, priority: null, work_base_ref: 'v0.2', with_requirement: true,
    }])
    expect(document.querySelector('[data-test="designer-flow-create"]')).toBeNull()
    expect(treeReads()).toBe(treeReadsBefore + 1)
    expect(w.findAll('[data-test="designer-flow-tab"]').map((tab) => [tab.attributes('data-flow-id'), tab.find('[role="tab"]').text()])).toEqual([
      ['p.core.0002', 'F2Scheduler'],
    ])
    expect(leftDock(w).attributes('data-unselected')).toBe('false')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'core', 'Engine', 'Scheduler'])
    expect(explorerRow(w, 'Scheduler').attributes('aria-current')).toBe('true')
    expect(recentEntries(await openRecent(w, 'flow'))).toEqual([['p.core.0002', 'Scheduler']])
    // The create invalidated the cached tree before the Flow was opened, yet the recent Group entry
    // carries the Group's name the dialog showed, not its `module:p:core` id.
    expect(recentEntries(await openRecent(w, 'group'))).toEqual([['module:p:core', 'core']])
  })

  it('keeps the recorded Group name instead of the raw id when a Flow is opened while the tree cache is empty', async () => {
    apiFake.on('POST /api/v1/groups', apiFake.ok({ group_id: 'p.ui.0009', created_at: '2026-10-08T00:00:00+09:00' }))
    const w = await mountShell()
    const store = useProjectStore()
    await doubleClick(w, 'UI 개선')
    await doubleClick(w, 'Designer v0.2')
    expect(recentEntries(await openRecent(w, 'group'))).toEqual([['module:p:ui', 'UI 개선']])

    // A create through the store drops the Project's cached tree.
    await store.createFlow({ projectId: 'p', moduleName: 'ui', title: 'elsewhere' })
    expect(store.getCachedGroupTree('p')).toBeUndefined()

    await chooseRecent(w, 'flow', 'p.ui.0001')
    expect(flowTabIds(w)).toEqual(['p.ui.0001'])
    expect(recentEntries(await openRecent(w, 'group'))).toEqual([['module:p:ui', 'UI 개선']])
    expect(JSON.parse(localStorage.getItem('fg_recent_groups') ?? '[]')).toEqual([{ id: 'module:p:ui', name: 'UI 개선', projectId: 'p' }])
  })
})
