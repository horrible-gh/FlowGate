/** What the items of the mobile row menus do: the Designer's windows, the requests they send and what the screen follows. */
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { useMobileContext } from '@/app/mobile/mobileContext'
import MobileFlowPicker from '@/app/mobile/screens/MobileFlowPicker.vue'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  chooseItem, mountMobile, openRowMenu, serveMobileTree, sheet, treeRow, writes, type MobileTreeServer,
} from '@testkit/seed/app/mobile/treeMenu'
import { dialog, q, submitButton, type } from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { baseView, choose, click, el, PATCH_ROUTE, state, WORK_BASE_ROUTE } from '@testkit/seed/features/designer/fileMenu/flowBaseBranchDialog'
import { branchOptions, OPTIONS_ROUTE } from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import { settle } from '@testkit/time/settle'

const ctx = useMobileContext()
const MODULE = 'PATCH /api/v1/projects/:project/modules/:module'
const DELETE_MODULE = 'DELETE /api/v1/projects/:project/modules/:module'
const FLOW_TITLE = 'PUT /api/v1/groups/:group'
const DISPOSE = 'POST /api/v1/groups/:group/dispose'
const store = () => useProjectStore()
const recentFlowIds = () => store().recentFlows.map((entry) => entry.id)

let server: MobileTreeServer
beforeEach(() => {
  server = serveMobileTree()
})

const without = (id: string) => { server.tree = server.tree.filter((node) => node.id !== id) }
const relabel = (id: string, change: Record<string, unknown>) => {
  server.tree = server.tree.map((node) => (node.id === id ? { ...node, ...change } : node))
}

/** The picker with the Flow Canvas open in the Conversation and in the recent lists. */
async function mountPicker(): Promise<VueWrapper> {
  const w = await mountMobile(MobileFlowPicker)
  store().recordRecentFlow({ id: 'p.ui.0002', name: 'Canvas', projectId: 'p', groupId: 'module:p:ui' })
  store().recordRecentGroup({ id: 'module:p:ui', name: 'UI', projectId: 'p' })
  store().recordRecentGroup({ id: 'module:p:api', name: 'API', projectId: 'p' })
  ctx.openFlow({ projectId: 'p', moduleId: 'module:p:ui', flowId: 'p.ui.0002', flowName: 'Canvas' })
  ctx.showHome('flows')
  await settle()
  return w
}

async function submit(): Promise<void> {
  submitButton().click()
  await settle(3)
}

/** Show the archived rows too, so a row archived elsewhere stays in the tree. */
async function includeArchived(w: VueWrapper): Promise<void> {
  await w.get('[data-test="project-explorer-include-archived"]').setValue(true)
  await settle(3)
}

/** Another screen changes the server's tree, and this one hears of it. */
async function elsewhere(change: () => void): Promise<void> {
  change()
  ctx.refreshTree()
  await settle(3)
}
const archivedElsewhere = (id: string) => () => {
  relabel(id, { archived: true, archived_at: '2026-01-01T00:00:00Z' })
  server.archive = () => ({ archived: true, eligible: false })
}

async function pressArchive(): Promise<void> {
  document.querySelectorAll<HTMLButtonElement>('.ui-confirm-actions button')[1]!.click()
  await settle(3)
}
const warning = () => document.querySelector('.ui-toast--warning .ui-toast-content')?.textContent?.trim()

describe('mobile Project menu', () => {
  it('Close project closes it, shows the project list and closes its open conversation', async () => {
    const w = await mountPicker()
    await openRowMenu(w, 'project', 'Alpha')
    await chooseItem('project.close')
    expect(store().currentProjectId).toBeNull()
    expect(ctx.state).toMatchObject({ tab: 'home', homeStep: 'projects', flow: null })
    expect(writes()).toEqual([])
  })

  it('Refresh reads the tree from the server again', async () => {
    const w = await mountPicker()
    relabel('module:p:ui', { title: 'UI renamed' })
    await openRowMenu(w, 'project', 'Alpha')
    await chooseItem('project.refresh')
    expect(w.text()).toContain('UI renamed')
  })

  it('New group opens the group dialog of the create button', async () => {
    const w = await mountPicker()
    await openRowMenu(w, 'project', 'Alpha')
    await chooseItem('project.newGroup')
    expect(q('designer-group-create')).not.toBeNull()
  })
})

describe('mobile Group menu', () => {
  it.each([['an administrator', true], ['anyone else', false]])('New flow opens the flow dialog on the pressed Group for %s', async (_who, admin) => {
    server = serveMobileTree({ admin })
    const w = await mountPicker()
    await openRowMenu(w, 'group', 'API')
    await chooseItem('group.newFlow')
    expect(q<HTMLSelectElement>('designer-flow-create-group')!.value).toBe('module:p:api')
    q('designer-flow-create-cancel')!.click()
    await settle()
    // The create button keeps its own rule.
    await w.get('[data-test="mobile-create"]').trigger('click')
    expect(w.find('[data-test="mobile-create-flow"]').exists()).toBe(admin)
  })

  it('New flow on an archived Group keeps it selected, and a refusal of the server shows in the dialog', async () => {
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions()))
    apiFake.on('POST /api/v1/groups', httpError(403, { ok: false, code: 'forbidden', message: 'Not allowed here' }))
    const w = await mountPicker()
    await includeArchived(w)
    await openRowMenu(w, 'group', 'Old')
    await chooseItem('group.newFlow')
    const group = () => q<HTMLSelectElement>('designer-flow-create-group')!
    expect(group().value).toBe('module:p:old')
    q('designer-flow-create-submit')!.click()
    await settle(3)
    expect(writes().map(([method, path, body]) => [method, path, (body as { module: string }).module])).toEqual([['POST', '/api/v1/groups', 'old']])
    expect(q('designer-flow-create-error')!.textContent!.trim()).not.toBe('')
    expect(group().value).toBe('module:p:old')
  })

  it.each([
    ['deleted', () => without('module:p:api')],
    ['archived', archivedElsewhere('module:p:api')],
  ])('confirming the archive of a Group %s elsewhere meanwhile sends nothing and says so', async (_how, change) => {
    const w = await mountPicker()
    await includeArchived(w)
    await openRowMenu(w, 'group', 'API')
    await chooseItem('group.archive')
    await elsewhere(change)
    await pressArchive()
    expect(writes()).toEqual([])
    expect(warning()).toBe('아카이브 상태를 변경하지 못했습니다.')
  })

  it('confirming the archive of a Group that is still there archives it', async () => {
    apiFake.on('POST /api/v1/projects/:project/modules/:module/archive', apiFake.ok({ ok: true, archived: true }))
    const w = await mountPicker()
    await openRowMenu(w, 'group', 'API')
    await chooseItem('group.archive')
    await pressArchive()
    expect(writes()).toEqual([['POST', '/api/v1/projects/p/modules/api/archive', {}]])
  })

  it('an identifier change moves the open conversation and the recent entries to the new ids and leaves the screen', async () => {
    apiFake.on(MODULE, () => {
      server.tree = server.tree.map((node) => JSON.parse(JSON.stringify(node).replaceAll('module:p:ui', 'module:p:web').replaceAll('p.ui.', 'p.web.')))
      relabel('module:p:web', { label: 'web' })
      return apiFake.ok({ ok: true, name: 'web', previous_name: 'ui', renamed_groups: { 'p.ui.0001': 'p.web.0001', 'p.ui.0002': 'p.web.0002' } })
    })
    const w = await mountPicker()
    await openRowMenu(w, 'group', 'UI')
    await chooseItem('group.rename')
    expect([q<HTMLInputElement>('dma-input')!.value, q<HTMLInputElement>('dma-ident')!.value]).toEqual(['UI', 'ui'])
    type('dma-ident', 'web')
    await settle()
    await submit()
    expect(writes()).toEqual([['PATCH', '/api/v1/projects/p/modules/ui', { title: 'UI', name: 'web' }]])
    expect(dialog()).toBeNull()
    expect(ctx.state).toMatchObject({ tab: 'home', homeStep: 'flows', flow: { flowId: 'p.web.0002', moduleId: 'module:p:web', flowName: 'Canvas' } })
    expect(recentFlowIds()).toEqual(['p.web.0002'])
    expect(store().recentGroups.map((entry) => entry.id)).toContain('module:p:web')
  })

  it('a refused rename says why in the window and changes nothing', async () => {
    apiFake.on(MODULE, httpError(409, { ok: false, code: 'module_identifier_taken', details: { holder: { title: 'API', module: 'api' } } }))
    const w = await mountPicker()
    await openRowMenu(w, 'group', 'UI')
    await chooseItem('group.rename')
    type('dma-ident', 'api')
    await settle()
    await submit()
    expect(q('dma-refusal')!.dataset.code).toBe('module_identifier_taken')
    expect(q('dma-refusal-text')!.textContent).toContain('API')
    expect(ctx.state.flow).toMatchObject({ flowId: 'p.ui.0002', moduleId: 'module:p:ui' })
  })

  it('a Group with Flows is not deleted: no request, and Archive instead archives it with an undo', async () => {
    apiFake.on('POST /api/v1/projects/:project/modules/:module/archive', apiFake.ok({ ok: true, archived: true }))
    const w = await mountPicker()
    await openRowMenu(w, 'group', 'UI')
    await chooseItem('group.delete')
    expect(q('dma-group-delete-blocked')!.dataset.count).toBe('3')
    expect(q('dma-submit')).toBeNull()
    expect(writes()).toEqual([])
    q('dma-archive-instead')!.click()
    await settle(3)
    expect(writes()).toEqual([['POST', '/api/v1/projects/p/modules/ui/archive', {}]])
    expect(dialog()).toBeNull()
    expect(document.querySelector('.ui-toast-action')?.textContent).toBe('되돌리기')
  })

  it('Archive instead goes once the Group is archived elsewhere', async () => {
    const w = await mountPicker()
    await includeArchived(w)
    await openRowMenu(w, 'group', 'UI')
    await chooseItem('group.delete')
    expect(q('dma-archive-instead')).not.toBeNull()
    await elsewhere(archivedElsewhere('module:p:ui'))
    expect(q('dma-group-delete-blocked')).not.toBeNull()
    expect(q('dma-archive-instead')).toBeNull()
  })

  it('an empty Group is deleted and leaves the tree and the recent list', async () => {
    apiFake.on(DELETE_MODULE, () => {
      without('module:p:api')
      return apiFake.ok({ ok: true, deleted: true })
    })
    const w = await mountPicker()
    await openRowMenu(w, 'group', 'API')
    await chooseItem('group.delete')
    await submit()
    expect(writes()).toEqual([['DELETE', '/api/v1/projects/p/modules/api', null]])
    expect(() => treeRow(w, 'API')).toThrow()
    expect(store().recentGroups.map((entry) => entry.id)).toEqual(['module:p:ui'])
  })

  it('a window whose Group has gone sends nothing', async () => {
    const w = await mountPicker()
    await openRowMenu(w, 'group', 'API')
    await chooseItem('group.delete')
    without('module:p:api')
    ctx.refreshTree()
    await settle(3)
    expect(q('dma-stale')).not.toBeNull()
    await submit()
    expect(writes()).toEqual([])
  })
})

describe('mobile Flow menu', () => {
  it('Rename changes the row, the conversation title and the recent entry at once', async () => {
    apiFake.on(FLOW_TITLE, () => {
      relabel('p.ui.0002', { label: 'Board' })
      return apiFake.ok({ ok: true })
    })
    const w = await mountPicker()
    await openRowMenu(w, 'flow', 'Canvas')
    await chooseItem('flow.rename')
    expect(q<HTMLInputElement>('dma-input')!.value).toBe('Canvas')
    type('dma-input', 'Board')
    await settle()
    await submit()
    expect(writes().map(([method, path]) => [method, path])).toEqual([['PUT', '/api/v1/groups/p.ui.0002']])
    expect(treeRow(w, 'Board').exists()).toBe(true)
    expect(ctx.state.flow?.flowName).toBe('Board')
    expect(store().recentFlows[0]?.name).toBe('Board')
  })

  it('Delete needs a reason, then closes the open conversation, shows the Flow list and drops the recent entry', async () => {
    apiFake.on(DISPOSE, () => {
      without('p.ui.0002')
      return apiFake.ok({ status: 'ok' })
    })
    const w = await mountPicker()
    await openRowMenu(w, 'flow', 'Canvas')
    ctx.showTab('chat')
    await chooseItem('flow.delete')
    expect(submitButton().disabled).toBe(true)
    type('dma-reason', 'duplicate')
    await settle()
    await submit()
    expect(writes()).toEqual([['POST', '/api/v1/groups/p.ui.0002/dispose', { reason_detail: 'duplicate' }]])
    expect(ctx.state).toMatchObject({ tab: 'home', homeStep: 'flows', flow: null })
    expect(recentFlowIds()).toEqual([])
    expect(() => treeRow(w, 'Canvas')).toThrow()
  })

  it('deleting another Flow leaves the open conversation alone, and a refusal stays in the window', async () => {
    apiFake.on(DISPOSE, apiFake.ok({ status: 'error', message: 'Group not found: p.ui.0001' }), apiFake.ok({ status: 'ok' }))
    const w = await mountPicker()
    await openRowMenu(w, 'flow', 'Designer')
    await chooseItem('flow.delete')
    type('dma-reason', 'test')
    await settle()
    await submit()
    expect(q('dma-refusal')!.dataset.reason).toBe('not_found')
    expect(ctx.state.flow?.flowId).toBe('p.ui.0002')
    await submit()
    expect(dialog()).toBeNull()
    expect(ctx.state.flow?.flowId).toBe('p.ui.0002')
  })

  it('Base branch opens its window on the pressed Flow', async () => {
    const w = await mountPicker()
    await openRowMenu(w, 'flow', 'Designer')
    await chooseItem('flow.baseBranch')
    expect(q('flow-base')).not.toBeNull()
    expect(apiFake.requests.some((request) => request.path.includes('p.ui.0001') && request.path.includes('work-base'))).toBe(true)
  })

  it.each([['flow.rename', 'dma-input'], ['flow.delete', 'dma-reason']])(
    '%s sends nothing once the Flow is archived elsewhere, though its row is still shown', async (command, field) => {
      const w = await mountPicker()
      await includeArchived(w)
      await openRowMenu(w, 'flow', 'Canvas')
      await chooseItem(command)
      type(field, 'Board')
      await settle()
      expect(submitButton().disabled).toBe(false)
      await elsewhere(archivedElsewhere('p.ui.0002'))
      expect(treeRow(w, 'Canvas').exists()).toBe(true)
      expect(q('dma-stale')).not.toBeNull()
      await submit()
      expect(writes()).toEqual([])
    })

  it('the open menu follows an archive made elsewhere', async () => {
    const w = await mountPicker()
    await includeArchived(w)
    await openRowMenu(w, 'flow', 'Canvas')
    await elsewhere(archivedElsewhere('p.ui.0002'))
    expect(sheet()!.querySelector('[data-test="mobile-action-flow.restore"]')).not.toBeNull()
    expect(sheet()!.querySelector<HTMLButtonElement>('[data-test="mobile-action-flow.rename"]')!.disabled).toBe(true)
  })

  it('confirming the archive of a Flow that has gone sends nothing', async () => {
    server.archive = () => ({ archived: false, eligible: true, completed: false })
    const w = await mountPicker()
    await openRowMenu(w, 'flow', 'Canvas')
    await chooseItem('flow.archive')
    await elsewhere(() => without('p.ui.0002'))
    await pressArchive()
    expect(writes()).toEqual([])
    expect(warning()).toBe('아카이브 상태를 변경하지 못했습니다.')
  })

  it.each([
    ['is still there', () => {}, 1],
    ['was deleted elsewhere', () => without('p.ui.0001'), 0],
    ['was archived elsewhere', archivedElsewhere('p.ui.0001'), 0],
  ])('Base branch saves only while the Flow %s', async (_state, change, saved) => {
    apiFake.on(WORK_BASE_ROUTE, apiFake.ok(baseView({ group_id: 'p.ui.0001' })))
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions()))
    apiFake.on(PATCH_ROUTE, apiFake.ok({ group_id: 'p.ui.0001' }))
    const w = await mountPicker()
    await includeArchived(w)
    await openRowMenu(w, 'flow', 'Designer')
    await chooseItem('flow.baseBranch')
    await choose('feature')
    await elsewhere(change)
    await click('save')
    expect(writes()).toHaveLength(saved)
    if (saved) expect(q('flow-base')).toBeNull()
    else expect([state(), el('message')!.textContent]).toEqual(['readonly', '저장하지 못했습니다'])
  })
})
