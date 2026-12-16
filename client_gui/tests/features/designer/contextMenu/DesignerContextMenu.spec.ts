import { afterEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'
import DesignerContextMenu from '@/features/designer/contextMenu/DesignerContextMenu.vue'
import { createDesignerMenuHost } from '@/features/designer/contextMenu/host'
import { openContextMenu } from '@/features/designer/contextMenu/entry'
import { firstConnected, modelFor, targets } from '@testkit/seed/features/designer/contextMenu/menuFixtures'
import { button, key, menuI18n, openMenu, q } from '@testkit/seed/features/designer/contextMenu/menuView'
import { settle } from '@testkit/time/settle'

let wrapper: VueWrapper | null = null
const cleanup: (() => void)[] = []
afterEach(() => {
  wrapper?.unmount(); wrapper = null
  cleanup.splice(0).forEach((fn) => fn())
})
async function setup(model = modelFor(targets[5])) {
  const opened = await openMenu(model)
  wrapper = opened.wrapper
  return opened
}

describe('Designer common context menu view', () => {
  it('rejects a click from a previous rendered generation while a new target awaits rendering', async () => {
    const host = createDesignerMenuHost()
    wrapper = mount(DesignerContextMenu, { props: { host }, attachTo: document.body, global: { plugins: [menuI18n()] } }) as VueWrapper
    host.open(modelFor({ kind: 'tab', flowId: 'old', tabIds: ['old', 'new'] }, undefined, { openTabIds: ['old', 'new'] }), { x: 1, y: 1 })
    await settle()
    const oldButton = document.querySelector<HTMLElement>('[data-key="tab.close"]')!
    host.open(modelFor({ kind: 'tab', flowId: 'new', tabIds: ['old', 'new'] }, undefined, { openTabIds: ['old', 'new'] }), { x: 2, y: 2 })
    oldButton.click()
    expect(wrapper.emitted('request')).toBeUndefined()
    expect(host.current.value?.model.target).toMatchObject({ flowId: 'new' })
    await settle()
    oldButton.click() // detached DOM from an earlier generation stays inert as well
    expect(wrapper.emitted('request')).toBeUndefined()
    document.querySelector<HTMLElement>('[data-key="tab.close"]')!.click()
    expect(wrapper.emitted('request')).toEqual([[{ command: 'tab.close', target: { kind: 'tab', flowId: 'new', tabIds: ['old', 'new'] } }]])
  })
  it('renders icons, separators, danger, child arrows and localized labels', async () => {
    const { i18n } = await setup(modelFor(targets[3]))
    expect(q('[data-level="0"]').textContent).toContain('새 폴더')
    expect(q('[data-level="0"]').querySelectorAll('[role="separator"]')).toHaveLength(3)
    expect(button('folder.git').getAttribute('aria-haspopup')).toBe('menu')
    expect(button('folder.delete').classList.contains('danger')).toBe(true)
    expect(button('folder.open').querySelector('[aria-hidden]')?.textContent).toBe('↗')
    i18n.global.locale.value = 'en'
    await nextTick()
    expect(button('folder.open').textContent).toContain('Open')
    i18n.global.locale.value = 'ja'
    await nextTick()
    expect(button('folder.open').textContent).toContain('開く')
  })
  it('opens an all-disabled menu, consumes once, focuses first, rejects click/Enter/Space and owns Escape', async () => {
    const locked = modelFor(targets[9], firstConnected, { progressed: true })
    const { host, trigger } = await setup(locked)
    expect(button('edge.disconnect').getAttribute('aria-disabled')).toBe('true')
    expect(document.activeElement).toBe(button('edge.disconnect'))
    const bubble = vi.fn()
    document.addEventListener('keydown', bubble)
    cleanup.push(() => document.removeEventListener('keydown', bubble))
    button('edge.disconnect').click()
    await key('Enter'); await key(' ')
    expect(wrapper!.emitted('request')).toBeUndefined()
    expect(host.current.value).not.toBeNull()
    bubble.mockClear()
    await key('Escape')
    expect(host.current.value).toBeNull()
    expect(document.activeElement).toBe(trigger)
    expect(bubble).not.toHaveBeenCalled()
    await key('Escape')
    expect(bubble).toHaveBeenCalledTimes(1)
    const ev = new MouseEvent('contextmenu', { cancelable: true })
    expect(openContextMenu(ev, host, locked)).toBe(true)
    expect(ev.defaultPrevented).toBe(true)
    expect(openContextMenu(ev, host, locked)).toBe(false)
  })
  it('focuses first enabled and arrows/Home/End visit disabled items, skipping separators', async () => {
    await setup(modelFor({ kind: 'tab', flowId: null, tabIds: ['f'] }))
    expect(document.activeElement).toBe(button('tab.closeAll'))
    await key('Home')
    expect(document.activeElement).toBe(button('tab.close'))
    await key('ArrowDown')
    expect(document.activeElement).toBe(button('tab.closeOthers'))
    await key('End')
    expect(document.activeElement).toBe(button('tab.closeAll'))
    await key('ArrowDown')
    expect(document.activeElement).toBe(button('tab.close'))
    await key('ArrowUp')
    expect(document.activeElement).toBe(button('tab.closeAll'))
  })
  it('opens submenus by hover/right/click, closes by left or another root item, and never requests a parent', async () => {
    await setup(modelFor(targets[3]))
    const parent = button('folder.git')
    parent.dispatchEvent(new MouseEvent('mouseenter'))
    await settle()
    expect(document.querySelector('[data-level="1"]')).not.toBeNull()
    expect(parent.getAttribute('aria-expanded')).toBe('true')
    button('folder.open').dispatchEvent(new MouseEvent('mouseenter'))
    await nextTick()
    expect(document.querySelector('[data-level="1"]')).toBeNull()
    parent.focus()
    await key('ArrowRight')
    expect(document.activeElement).toBe(button('folder.git.changes'))
    await key('ArrowLeft')
    expect(document.querySelector('[data-level="1"]')).toBeNull()
    expect(document.activeElement).toBe(parent)
    parent.click()
    await settle()
    expect(wrapper!.emitted('request')).toBeUndefined()
    button('folder.git.history').click()
    await nextTick()
    expect(wrapper!.emitted('request')).toEqual([[{ command: 'folder.git.history', target: targets[3] }]])
  })
  it('does not open disabled parents even when all children remain visible definitions', async () => {
    await setup(modelFor(targets[3], undefined, { git: 'denied' }))
    const parent = button('folder.git')
    expect(parent.title).toBe('Git 읽기 권한 없음')
    parent.dispatchEvent(new MouseEvent('mouseenter')); parent.click(); parent.focus()
    await key('ArrowRight'); await key('Enter')
    expect(document.querySelector('[data-level="1"]')).toBeNull()
    expect(wrapper!.emitted('request')).toBeUndefined()
  })
  it('selects a leaf exactly once with the opening snapshot and returns focus', async () => {
    const target = { kind: 'tab', flowId: 'f', tabIds: ['f', 'other'] } as const
    const { host, trigger } = await setup(modelFor(target))
    const oldButton = button('tab.close')
    const generation = host.current.value!.generation
    oldButton.click(); oldButton.click()
    await nextTick()
    expect(wrapper!.emitted('request')).toEqual([[{ command: 'tab.close', target }]])
    expect(host.select('tab.close', generation)).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })
  it('selects a card child by Space with its exact input definition', async () => {
    const { host } = await setup(modelFor(targets[6], firstConnected))
    button('canvas.addCard').focus()
    await key('ArrowRight')
    await key('End')
    await key(' ')
    const request = (wrapper!.emitted('request')![0] as any[])[0]
    expect(request.command).toBe('canvas.addCard')
    expect(request.definition).toMatchObject({ itemId: 'exec', nodeKind: 'exec', docType: null })
    expect(request.target).toEqual(targets[6])
    expect(host.current.value).toBeNull()
  })
  it('replaces one owned session and rejects stale selection and invalidation', async () => {
    const { host, trigger } = await setup()
    const old = host.current.value!.generation
    const replacement = host.open(modelFor(targets[2]), { x: 90, y: 100 })!
    expect(replacement).toBeGreaterThan(old)
    expect(host.select('tab.close', old)).toBeNull()
    expect(host.invalidate(old)).toBe(false)
    await settle()
    expect(document.querySelectorAll('[data-level="0"]')).toHaveLength(1)
    expect(button('flow.rename')).not.toBeNull()
    expect(host.invalidate(replacement)).toBe(true)
    expect(document.activeElement).toBe(trigger)
  })
  it.each(['pointerdown', 'mousedown', 'contextmenu', 'scroll', 'resize', 'invalidate'])('closes and restores focus on %s', async (type) => {
    const { host, trigger } = await setup()
    if (type === 'resize') window.dispatchEvent(new Event(type))
    else if (type === 'invalidate') host.invalidate(host.current.value!.generation)
    else document.body.dispatchEvent(new Event(type, { bubbles: true }))
    await nextTick()
    expect(host.current.value).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })
  it('ignores the scroll of an unrelated panel such as the chat log loading', async () => {
    const { host } = await setup()
    const chatLog = document.createElement('div')
    chatLog.className = 'conv-log'
    chatLog.append(document.createElement('p'))
    document.body.append(chatLog)
    chatLog.dispatchEvent(new Event('scroll'))
    chatLog.firstElementChild!.dispatchEvent(new Event('scroll'))
    await nextTick()
    expect(host.current.value).not.toBeNull()
    document.dispatchEvent(new Event('scroll'))
    await nextTick()
    expect(host.current.value).toBeNull()
  })
  it('anchors on the right-clicked element: its scroll area closes, a sibling panel does not', async () => {
    const host = createDesignerMenuHost()
    wrapper = mount(DesignerContextMenu, { props: { host }, attachTo: document.body, global: { plugins: [menuI18n()] } }) as VueWrapper
    const canvas = document.createElement('div')
    const card = document.createElement('div')
    canvas.append(card)
    const chatLog = document.createElement('div')
    document.body.append(canvas, chatLog)
    const open = () => card.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))
    const remove = (() => { const fn = () => host.open(modelFor(targets[5]), { x: 40, y: 50 }); card.addEventListener('contextmenu', fn); return () => card.removeEventListener('contextmenu', fn) })()
    cleanup.push(remove)
    open()
    await settle()
    expect(host.current.value).not.toBeNull()
    chatLog.dispatchEvent(new Event('scroll'))
    await nextTick()
    expect(host.current.value).not.toBeNull()
    canvas.dispatchEvent(new Event('scroll'))
    await nextTick()
    expect(host.current.value).toBeNull()
    open()
    await settle()
    card.dispatchEvent(new Event('scroll'))
    await nextTick()
    expect(host.current.value).toBeNull()
  })
  it('keeps internal scroll and contextmenu inside, then restores fallback if trigger disappears', async () => {
    const { host, trigger } = await setup()
    q('[data-level="0"]').dispatchEvent(new Event('scroll', { bubbles: true }))
    const right = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
    button('tab.close').dispatchEvent(right)
    expect(right.defaultPrevented).toBe(true)
    expect(host.current.value).not.toBeNull()
    const fallback = document.createElement('button')
    document.body.append(fallback)
    host.open(modelFor(targets[5]), { x: 1, y: 1 }, fallback)
    trigger.remove()
    host.close()
    expect(document.activeElement).toBe(fallback)
  })
})
