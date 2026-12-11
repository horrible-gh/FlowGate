import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import FlowTerminalWindow from '@/features/designer/flowTerminal/FlowTerminalWindow.vue'
import { modelessKindOf, modelessTaskbarHeight, modelessWindows } from '@/core/overlay/modelessRegistry'
import DesignerTaskbar from '@/features/designer/shell/DesignerTaskbar.vue'
import { KIND_ICONS, PIN_ICONS } from '@/features/designer/shell/taskbarIcons'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { elementSize } from '@testkit/browser/elementSize'
import { webSocketFake } from '@testkit/browser/webSocketFake'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { terminals } from '@testkit/modules/xterm'
import { CLOSE_ROUTE, session, signInAs } from '@testkit/seed/features/designer/flowTerminal/terminalFixtures'

const NAME = '터미널 · F114 환경변수·패스 관리'
const SESSION = { session_id: 'ts_1', cwd: '/srv/flowgate/worktrees/p/0119', ticket: 'tk-1', ticket_expires_in: 30 }

let sockets: ReturnType<typeof webSocketFake>
let closeRoute: RouteHandle

beforeEach(() => {
  signInAs(true)
  terminals.length = 0
  sockets = webSocketFake()
  closeRoute = apiFake.on(CLOSE_ROUTE, apiFake.ok(undefined, 204))
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok({ settings: { designer_taskbar_style: 'flowgate' } }))
})

const windowEl = () => document.body.querySelector<HTMLElement>('[data-test="flow-terminal-window"]')!
const minimizeButton = () => document.body.querySelector<HTMLButtonElement>('[data-test="flow-terminal-minimize"]')!
const geometry = (el: HTMLElement) => [el.style.left, el.style.top, el.style.width, el.style.height]

/** Mounts the Designer taskbar on a 1100 px wide page. */
async function bar(): Promise<VueWrapper> {
  elementSize(HTMLElement.prototype, { width: 1100 })
  const { wrapper } = await mountApp(DesignerTaskbar, { route: '/' })
  return wrapper
}

async function terminal(props: Record<string, unknown> = {}): Promise<VueWrapper> {
  const { wrapper } = await mountApp(FlowTerminalWindow, {
    props: { flowId: 'p.m.0114', title: 'F114 환경변수·패스 관리', session: SESSION, position: 0, visible: true, focused: true, zIndex: 10, ...props },
  })
  await waitUntil(() => expect(terminals).toHaveLength(1))
  await settle(3)
  return wrapper
}

describe('FlowTerminalWindow — minimize to the Designer taskbar', () => {
  it('minimized, the window leaves the screen and stays as a taskbar item; the item brings it back as it was', async () => {
    const taskbar = await bar()
    const win = await terminal()
    expect(modelessTaskbarHeight.value).toBeGreaterThan(0)
    expect(taskbar.find('.minimized-item').exists()).toBe(false)
    const before = geometry(windowEl())

    minimizeButton().click()
    await settle(3)
    expect(windowEl().style.display).toBe('none')
    const items = taskbar.findAll('.minimized-item')
    expect(items).toHaveLength(1)
    expect(items[0].attributes('data-kind')).toBe('terminal')
    expect(items[0].attributes('aria-label')).toBe(NAME)
    expect(items[0].text()).toBe(NAME)
    expect(items[0].get('path').attributes('d')).toBe(PIN_ICONS.terminal)
    // The shell goes on: nothing is closed.
    expect(sockets.sockets).toHaveLength(1)
    expect(sockets.latest().closedBy).toBeNull()
    expect(closeRoute.requests).toHaveLength(0)

    const focusedBefore = terminals[0].focusCount
    await items[0].trigger('click')
    await settle(3)
    expect(windowEl().style.display).not.toBe('none')
    expect(windowEl().dataset.minimized).toBeUndefined()
    expect(geometry(windowEl())).toEqual(before)
    expect(taskbar.find('.minimized-item').exists()).toBe(false)
    expect(win.emitted('focus')).toBeTruthy()
    expect(terminals[0].focusCount).toBeGreaterThan(focusedBefore)
    expect(closeRoute.requests).toHaveLength(0)
  })

  it('reveal brings a minimized window back from the taskbar too', async () => {
    const taskbar = await bar()
    const win = await terminal()
    minimizeButton().click()
    await settle(3)
    expect(taskbar.findAll('.minimized-item')).toHaveLength(1)
    exposed<{ reveal: () => void }>(win).reveal()
    await settle(3)
    expect(windowEl().style.display).not.toBe('none')
    expect(taskbar.find('.minimized-item').exists()).toBe(false)
  })

  it('without a taskbar minimizing keeps the title bar, as before', async () => {
    await terminal()
    expect(modelessTaskbarHeight.value).toBe(0)
    minimizeButton().click()
    await settle(3)
    expect(windowEl().style.display).not.toBe('none')
    expect(windowEl().dataset.minimized).toBe('true')
    expect(document.body.querySelector('[data-test="flow-terminal-cwd"]')).not.toBeNull()
  })

  it('a terminal of another Flow tab or one filling the Designer has no taskbar item; closing removes it', async () => {
    const taskbar = await bar()
    const win = await terminal()
    minimizeButton().click()
    await settle(3)
    expect(taskbar.findAll('.minimized-item')).toHaveLength(1)

    await win.setProps({ visible: false })
    await settle(3)
    expect(taskbar.find('.minimized-item').exists()).toBe(false)
    await win.setProps({ visible: true })
    await settle(3)
    expect(taskbar.findAll('.minimized-item')).toHaveLength(1)

    const fill = document.createElement('div')
    document.body.appendChild(fill)
    await win.setProps({ designer: true, fillTarget: fill })
    await settle(3)
    expect(taskbar.find('.minimized-item').exists()).toBe(false)
    expect(modelessWindows.value).toHaveLength(0)
    await win.setProps({ designer: false })
    await settle(3)
    // Back from the Designer the window is open (not minimized), so it is listed but not shown on the taskbar.
    expect(modelessWindows.value.map((entry) => entry.minimized)).toEqual([false])
    expect(windowEl().style.display).not.toBe('none')

    win.unmount()
    expect(modelessWindows.value).toHaveLength(0)
  })

  it('the terminal kind has its own icon, the same as the pinned [Terminal] button', () => {
    expect(modelessKindOf({ kind: 'terminal', color: '#34c7a5' })).toBe('terminal')
    expect(KIND_ICONS.terminal).toBe(PIN_ICONS.terminal)
  })
})
