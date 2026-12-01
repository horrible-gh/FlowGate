/** flowgate.v02test.0119 (터미널 최소화 동작): the floating terminal window is one of the Designer taskbar's windows.
 *  Minimized, it leaves the screen and stays as a taskbar item (the terminal icon, "터미널 · Flow name"); pressing the
 *  item — or the [터미널] buttons, which call `reveal` — brings it back at the place and size it had, and the shell is
 *  never ended meanwhile. Without a taskbar minimizing keeps the title bar, as before. A terminal that fills the
 *  Designer, or that belongs to another Flow tab, has no taskbar item. */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

const api = vi.hoisted(() => ({ closeTerminalSession: vi.fn(async () => {}) }))
const xterm = vi.hoisted(() => ({ terminals: [] as any[] }))

vi.mock('@shared/api', async (original) => ({
  ...(await original<typeof import('@shared/api')>()),
  getRequest: vi.fn(async () => ({ data: { settings: { designer_taskbar_style: 'flowgate' } } })),
}))
vi.mock('@/features/designer/flowTerminal/api', async (original) => ({
  ...(await original<typeof import('@/features/designer/flowTerminal/api')>()),
  closeTerminalSession: api.closeTerminalSession,
}))
vi.mock('@xterm/xterm/css/xterm.css', () => ({}))
vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    cols = 97
    rows = 31
    focused = 0
    constructor() { xterm.terminals.push(this) }
    loadAddon() {}
    open() {}
    attachCustomKeyEventHandler() {}
    onData() {}
    onResize() {}
    write() {}
    focus() { this.focused++ }
    dispose() {}
  },
}))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit() {} } }))

class FakeSocket {
  static CONNECTING = 0
  static OPEN = 1
  static CLOSING = 2
  static CLOSED = 3
  static all: FakeSocket[] = []
  readyState = FakeSocket.OPEN
  closed = false
  onopen: (() => void) | null = null
  onmessage: ((event: { data: unknown }) => void) | null = null
  onclose: (() => void) | null = null
  constructor(public url: string) { FakeSocket.all.push(this) }
  send() {}
  close() { this.closed = true }
}

import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { modelessKindOf, modelessTaskbarHeight, modelessWindows } from '@/core/overlay/modelessRegistry'
import FlowTerminalWindow from '@/features/designer/flowTerminal/FlowTerminalWindow.vue'
import DesignerTaskbar from '@/features/designer/shell/DesignerTaskbar.vue'
import { KIND_ICONS, PIN_ICONS } from '@/features/designer/shell/taskbarIcons'

registerAppMessages(i18n)

const SESSION = { session_id: 'ts_1', cwd: '/srv/flowgate/worktrees/p/0119', ticket: 'tk-1', ticket_expires_in: 30 }
const NAME = '터미널 · F114 환경변수·패스 관리'
const mounted: VueWrapper<any>[] = []
const windowEl = () => document.body.querySelector<HTMLElement>('[data-test="flow-terminal-window"]')!
const minimizeButton = () => document.body.querySelector<HTMLButtonElement>('[data-test="flow-terminal-minimize"]')!
const geometry = (el: HTMLElement) => [el.style.left, el.style.top, el.style.width, el.style.height]

function bar() {
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(1100)
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
  const wrapper = mount(DesignerTaskbar, { global: { plugins: [i18n, router] }, attachTo: document.body })
  mounted.push(wrapper)
  return wrapper
}
async function terminal(props: Record<string, unknown> = {}) {
  const wrapper = mount(FlowTerminalWindow, {
    props: { flowId: 'p.m.0114', title: 'F114 환경변수·패스 관리', session: SESSION, position: 0, visible: true, focused: true, zIndex: 10, ...props },
    global: { plugins: [i18n] },
    attachTo: document.body,
  })
  mounted.push(wrapper)
  await vi.waitFor(() => expect(xterm.terminals).toHaveLength(1))
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  xterm.terminals.length = 0
  FakeSocket.all.length = 0
  api.closeTerminalSession.mockClear()
  vi.stubGlobal('WebSocket', FakeSocket)
})
afterEach(() => {
  mounted.splice(0).reverse().forEach(w => w.unmount())
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('FlowTerminalWindow — minimize to the Designer taskbar (F119)', () => {
  it('minimized, the window leaves the screen and stays as a taskbar item; the item brings it back as it was', async () => {
    const taskbar = bar()
    const win = await terminal()
    expect(modelessTaskbarHeight.value).toBeGreaterThan(0)
    expect(taskbar.find('.minimized-item').exists()).toBe(false)
    const before = geometry(windowEl())

    minimizeButton().click()
    await flushPromises()
    expect(windowEl().style.display).toBe('none')
    const items = taskbar.findAll('.minimized-item')
    expect(items).toHaveLength(1)
    expect(items[0].attributes('data-kind')).toBe('terminal')
    expect(items[0].attributes('aria-label')).toBe(NAME)
    expect(items[0].text()).toBe(NAME)
    expect(items[0].get('path').attributes('d')).toBe(PIN_ICONS.terminal)
    // The shell goes on: nothing is closed.
    expect(FakeSocket.all).toHaveLength(1)
    expect(FakeSocket.all[0].closed).toBe(false)
    expect(api.closeTerminalSession).not.toHaveBeenCalled()

    const focusedBefore = xterm.terminals[0].focused
    await items[0].trigger('click')
    await flushPromises()
    expect(windowEl().style.display).not.toBe('none')
    expect(windowEl().dataset.minimized).toBeUndefined()
    expect(geometry(windowEl())).toEqual(before)
    expect(taskbar.find('.minimized-item').exists()).toBe(false)
    expect(win.emitted('focus')).toBeTruthy()
    expect(xterm.terminals[0].focused).toBeGreaterThan(focusedBefore)
    expect(api.closeTerminalSession).not.toHaveBeenCalled()
  })

  it('the [터미널] buttons (reveal) bring a minimized window back from the taskbar too', async () => {
    const taskbar = bar()
    const win = await terminal()
    minimizeButton().click()
    await flushPromises()
    expect(taskbar.findAll('.minimized-item')).toHaveLength(1)
    win.vm.reveal()
    await flushPromises()
    expect(windowEl().style.display).not.toBe('none')
    expect(taskbar.find('.minimized-item').exists()).toBe(false)
  })

  it('without a taskbar minimizing keeps the title bar, as before', async () => {
    await terminal()
    expect(modelessTaskbarHeight.value).toBe(0)
    minimizeButton().click()
    await flushPromises()
    expect(windowEl().style.display).not.toBe('none')
    expect(windowEl().dataset.minimized).toBe('true')
    expect(document.body.querySelector('[data-test="flow-terminal-cwd"]')).not.toBeNull()
  })

  it('a terminal of another Flow tab or one filling the Designer has no taskbar item; closing removes it', async () => {
    const taskbar = bar()
    const win = await terminal()
    minimizeButton().click()
    await flushPromises()
    expect(taskbar.findAll('.minimized-item')).toHaveLength(1)

    await win.setProps({ visible: false })
    await flushPromises()
    expect(taskbar.find('.minimized-item').exists()).toBe(false)
    await win.setProps({ visible: true })
    await flushPromises()
    expect(taskbar.findAll('.minimized-item')).toHaveLength(1)

    const fill = document.createElement('div')
    document.body.appendChild(fill)
    await win.setProps({ designer: true, fillTarget: fill })
    await flushPromises()
    expect(taskbar.find('.minimized-item').exists()).toBe(false)
    expect(modelessWindows.value).toHaveLength(0)
    await win.setProps({ designer: false })
    await flushPromises()
    // Back from the Designer the window is open (not minimized), so it is listed but not shown on the taskbar.
    expect(modelessWindows.value.map(entry => entry.minimized)).toEqual([false])
    expect(windowEl().style.display).not.toBe('none')

    win.unmount()
    mounted.splice(mounted.indexOf(win), 1)
    expect(modelessWindows.value).toHaveLength(0)
  })

  it('the terminal kind has its own icon, the same as the pinned [터미널] button', () => {
    expect(modelessKindOf({ kind: 'terminal', color: '#34c7a5' })).toBe('terminal')
    expect(KIND_ICONS.terminal).toBe(PIN_ICONS.terminal)
  })
})
