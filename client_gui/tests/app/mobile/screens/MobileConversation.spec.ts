/** The ⋯ of the Conversation head: the menu of the open Flow, the same as its row in the tree. */
import { defineComponent, h } from 'vue'
import { beforeEach, describe, expect, it } from 'vitest'
import { useMobileContext } from '@/app/mobile/mobileContext'
import MobileConversation from '@/app/mobile/screens/MobileConversation.vue'
import MobileFlowPicker from '@/app/mobile/screens/MobileFlowPicker.vue'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import {
  chooseItem, mountMobile, openRowMenu, serveMobileTree, sheet, shownItems, sheetItem, writes, type MobileTreeServer,
} from '@testkit/seed/app/mobile/treeMenu'
import { q, submitButton, type } from '@testkit/seed/features/designer/contextMenu/attach/menuActionWindow'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const ctx = useMobileContext()
// Only the head of the Conversation is under test: the panel stand-in draws the slots the screen fills.
const ConversationPanel = defineComponent({
  setup: (_props, { slots }) => () => h('div', [slots['header-title']?.(), slots['header-after']?.()]),
})
const stubs = { ConversationPanel, FlowAttachmentHost: true }
const both = defineComponent({ setup: () => () => [h(MobileFlowPicker), h(MobileConversation, { active: true })] })
const openFlow = (flowId = 'p.ui.0002', flowName = 'Canvas') =>
  ctx.openFlow({ projectId: 'p', moduleId: 'module:p:ui', flowId, flowName })

let server: MobileTreeServer
beforeEach(() => {
  server = serveMobileTree()
})

async function pressMore(): Promise<void> {
  q('mobile-conv-more')!.click()
  await settle(3)
}

describe('mobile Conversation head menu', () => {
  it.each([
    ['an ordinary', 'p.ui.0002', 'Canvas', {}],
    ['a running', 'p.ui.0002', 'Canvas', { 'p.ui.0002': 'running' }],
    ['an archived', 'p.ui.0003', 'Draft', {}],
  ])('shows for %s Flow exactly what its row shows', async (_state, flowId, name, runs) => {
    server.runs = runs
    const w = await mountMobile(both, { stubs, prepare: () => openFlow(flowId, name) })
    await w.get('[data-test="project-explorer-include-archived"]').setValue(true)
    await settle(3)
    await openRowMenu(w, 'flow', name)
    const row = shownItems()
    expect(row).toHaveLength(6)
    q('mobile-action-cancel')!.click()
    await settle()
    await pressMore()
    expect(shownItems()).toEqual(row)
    expect(sheet()!.querySelector('.mas-head')!.textContent).toBe(`${name}지금 보고 있는 플로우`)
  })

  it('Archive turns the Conversation read-only at once; its bar restores the Flow', async () => {
    apiFake.on('POST /api/v1/flows/:flow/archive', () => {
      server.archive = () => ({ archived: true, eligible: false })
      return apiFake.ok({ ok: true, archived: true, eligible: false })
    })
    await mountMobile(MobileConversation, { props: { active: true }, stubs, prepare: () => openFlow() })
    await pressMore()
    await chooseItem('flow.archive')
    expect(writes()).toEqual([['POST', '/api/v1/flows/p.ui.0002/archive', {}]])
    expect(q('mobile-conv-restore')).not.toBeNull()
    expect(Array.from(document.querySelectorAll('.ui-toast-action')).map((button) => button.textContent)).toEqual(['되돌리기', '프로젝트로'])
    await pressMore()
    expect(sheetItem('flow.restore')).not.toBeNull()
    expect(sheetItem('flow.delete')!.disabled).toBe(true)
  })

  it('Rename and Delete act on the open Flow; after the delete the Flow list shows', async () => {
    apiFake.on('PUT /api/v1/groups/:group', apiFake.ok({ ok: true }))
    apiFake.on('POST /api/v1/groups/:group/dispose', apiFake.ok({ status: 'ok' }))
    const w = await mountMobile(MobileConversation, { props: { active: true }, stubs, prepare: () => openFlow() })
    await pressMore()
    await chooseItem('flow.rename')
    // No tree was read here: the window still names the Flow.
    expect(q<HTMLInputElement>('dma-input')!.value).toBe('Canvas')
    type('dma-input', 'Board')
    await settle()
    submitButton().click()
    await settle(3)
    expect(w.get('[data-test="mobile-conv-crumb"]').text()).toContain('Board')
    await pressMore()
    await chooseItem('flow.delete')
    type('dma-reason', 'test')
    await settle()
    submitButton().click()
    await settle(3)
    expect(ctx.state).toMatchObject({ tab: 'home', homeStep: 'flows', flow: null })
    expect(w.find('[data-test="mobile-conv-empty"]').exists()).toBe(true)
  })

  const readTree = () => useProjectStore().fetchGroupTree('p', { includeTerminal: true, includeArchived: true, force: true })
  const moreOff = () => q<HTMLButtonElement>('mobile-conv-more')!.disabled

  it('a Flow deleted elsewhere sends nothing, and its menu does not open again', async () => {
    await mountMobile(MobileConversation, { props: { active: true }, stubs, prepare: () => openFlow() })
    await readTree()
    await pressMore()
    await chooseItem('flow.delete')
    type('dma-reason', 'test')
    server.tree = server.tree.filter((node) => node.id !== 'p.ui.0002')
    await readTree()
    await settle()
    expect(q('dma-stale')).not.toBeNull()
    submitButton().click()
    await settle(3)
    expect(writes()).toEqual([])
    q('dma-cancel')!.click()
    await settle()
    await pressMore()
    expect([moreOff(), sheet()]).toEqual([true, null])
    // A dropped cache (any change of the Project) does not bring the Flow back.
    useProjectStore().invalidateGroupTree('p')
    await settle()
    await pressMore()
    expect([moreOff(), sheet()]).toEqual([true, null])
    expect(writes()).toEqual([])
  })

  it('a Flow marked as deleted in the tree has no menu, and leaving and coming back does not change that', async () => {
    server.tree = server.tree.map((node) => (node.id === 'p.ui.0002' ? { ...node, is_discarded: true } : node))
    await mountMobile(MobileConversation, { props: { active: true }, stubs, prepare: () => openFlow() })
    await readTree()
    await settle()
    expect(moreOff()).toBe(true)
    openFlow('p.ui.0001', 'Designer')
    await settle(3)
    expect(moreOff()).toBe(false)
    openFlow()
    await settle(3)
    expect(moreOff()).toBe(true)
  })

  it('a Flow made a moment ago has its menu before any tree lists it, and loses it only when it is deleted', async () => {
    await mountMobile(MobileConversation, { props: { active: true }, stubs, prepare: () => openFlow('p.ui.0004', 'Fresh') })
    await readTree()
    await settle()
    await pressMore()
    expect(sheetItem('flow.rename')!.disabled).toBe(false)
    q('mobile-action-cancel')!.click()
    const before = server.tree
    server.tree = [...before, { ...before.find((node) => node.id === 'p.ui.0002')!, id: 'p.ui.0004', label: 'Fresh', number: '0004' }]
    await readTree()
    await settle()
    expect(moreOff()).toBe(false)
    server.tree = before
    await readTree()
    await settle()
    expect(moreOff()).toBe(true)
  })

  it('a window sends nothing once the open Flow is archived elsewhere', async () => {
    const stream = projectEventFrames()
    await mountMobile(MobileConversation, { props: { active: true }, stubs, prepare: () => openFlow() })
    stream.open()
    await settle(3)
    await pressMore()
    await chooseItem('flow.rename')
    type('dma-input', 'Board')
    await settle()
    expect(submitButton().disabled).toBe(false)
    server.archive = () => ({ archived: true, eligible: false })
    stream.emit('group_view_refresh', { groupId: 'p.ui.0002', project: 'p' })
    await settle(3)
    expect(q('dma-stale')).not.toBeNull()
    submitButton().click()
    await settle(3)
    expect(writes()).toEqual([])
  })
})
