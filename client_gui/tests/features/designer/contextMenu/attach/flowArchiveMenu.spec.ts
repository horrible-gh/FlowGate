/**
 * The clicked Flow's archive menu through the connector: the archive state is read for the clicked row, not for the open
 * Flow, late reads are discarded, and alive / busy / running are re-checked when the item runs.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick, reactive } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'
import DesignerContextMenu from '@/features/designer/contextMenu/DesignerContextMenu.vue'
import { useDesignerContextMenu } from '@/features/designer/contextMenu/attach/designerMenuConnector'
import { button, menuI18n } from '@testkit/seed/features/designer/contextMenu/menuView'
import { settle } from '@testkit/time/settle'

let wrapper: VueWrapper | null = null
afterEach(() => {
  wrapper?.unmount(); wrapper = null
})

async function connect(read: ReturnType<typeof vi.fn>) {
  const archiveFlow = vi.fn(async () => {})
  const restoreFlow = vi.fn(async () => {})
  let connector!: ReturnType<typeof useDesignerContextMenu>
  const scope = reactive({ alive: true, busy: false, running: false })
  const Harness = defineComponent({ setup() {
    connector = useDesignerContextMenu({
      center: reactive({ state: { projectId: 'p', activeFlowId: 'open-flow', tabs: [] } }) as any,
      projectId: () => 'p', canSelectAll: () => false, selectAll: vi.fn(), openGroupCreate: vi.fn(),
      openFlowCreate: vi.fn(), selectPalette: vi.fn(), arrange: { groups: [], enabled: () => false, run: vi.fn() },
      archive: { read, busy: () => scope.busy, running: () => scope.running, archiveFlow, restoreFlow },
    })
    return () => h(DesignerContextMenu, { host: connector.host, onRequest: connector.run })
  } })
  wrapper = mount(Harness, { attachTo: document.body, global: { plugins: [menuI18n()] } }) as VueWrapper
  const open = (flowId: string) => connector.api.project(new MouseEvent('contextmenu', { cancelable: true }),
    { kind: 'flow', projectId: 'p', groupId: 'module:p:ui', flowId }, null, () => scope.alive)
  return { connector, open, scope, archiveFlow, restoreFlow }
}

describe('clicked Flow archive menu', () => {
  it('reads the clicked row and archives it once, without using the open Flow', async () => {
    const read = vi.fn(async () => ({ archived: false, eligible: true }))
    const c = await connect(read)
    c.open('other-flow')
    await settle()
    expect(read).toHaveBeenCalledTimes(1)
    expect(read).toHaveBeenCalledWith('other-flow')
    const entry = button('flow.archive')
    entry.click(); entry.click()
    await settle()
    expect(c.archiveFlow).toHaveBeenCalledTimes(1)
    expect(c.archiveFlow).toHaveBeenCalledWith('p', 'other-flow')
  })
  it('blocks a running clicked Flow even when eligible and rechecks after the menu opens', async () => {
    const c = await connect(vi.fn(async () => ({ archived: false, eligible: true })))
    c.scope.running = true
    c.open('other-flow')
    await settle()
    expect(button('flow.archive').getAttribute('aria-disabled')).toBe('true')
    button('flow.archive').click()
    expect(c.archiveFlow).not.toHaveBeenCalled()
    c.scope.running = false
    c.open('other-flow')
    await settle()
    expect(button('flow.archive').getAttribute('aria-disabled')).toBe('false')
    c.scope.running = true
    button('flow.archive').click()
    await settle()
    expect(c.archiveFlow).not.toHaveBeenCalled()
  })
  it('restores archived rows and keeps project/group menus unchanged', async () => {
    const read = vi.fn(async () => ({ archived: true, eligible: false }))
    const c = await connect(read)
    c.open('archived')
    await settle()
    expect(document.querySelector('[data-key="flow.archive"]')).toBeNull()
    button('flow.restore').click()
    await settle()
    expect(c.restoreFlow).toHaveBeenCalledTimes(1)
    expect(c.restoreFlow).toHaveBeenCalledWith('p', 'archived')
    c.connector.api.project(new MouseEvent('contextmenu', { cancelable: true }), { kind: 'project', projectId: 'p' })
    await settle()
    expect(document.querySelector('[data-key="flow.restore"]')).toBeNull()
    expect(c.connector.host.current.value!.model.items.map((i) => i.key)).toEqual(['project.newGroup'])
    c.connector.api.project(new MouseEvent('contextmenu', { cancelable: true }), { kind: 'group', projectId: 'p', groupId: 'g' })
    await settle()
    expect(c.connector.host.current.value!.model.items.map((i) => i.key)).toEqual(['group.newFlow', 'group-rename', 'group.rename'])
    expect(read).toHaveBeenCalledTimes(1)
  })
  it('discards late reads and rechecks alive/busy at execution', async () => {
    let answer!: (state: { archived: boolean; eligible: boolean }) => void
    const read = vi.fn(() => new Promise<{ archived: boolean; eligible: boolean }>((resolve) => { answer = resolve }))
    const c = await connect(read)
    c.open('old')
    c.connector.api.project(new MouseEvent('contextmenu', { cancelable: true }), { kind: 'project', projectId: 'p' })
    answer({ archived: false, eligible: true })
    await settle()
    expect(c.connector.host.current.value!.model.target.kind).toBe('project')
    c.open('new')
    answer({ archived: false, eligible: true })
    await settle()
    c.scope.busy = true
    button('flow.archive').click()
    await settle()
    expect(c.archiveFlow).not.toHaveBeenCalled()
    c.scope.busy = false
    c.open('gone')
    answer({ archived: false, eligible: true })
    await settle()
    c.scope.alive = false
    await nextTick()
    expect(c.connector.host.current.value).toBeNull()
  })
})
