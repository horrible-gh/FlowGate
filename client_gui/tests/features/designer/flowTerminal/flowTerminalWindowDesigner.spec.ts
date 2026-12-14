import { beforeEach, describe, expect, it } from 'vitest'
import FlowTerminalWindow from '@/features/designer/flowTerminal/FlowTerminalWindow.vue'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake, type ResizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { webSocketFake, type WebSocketFake } from '@testkit/browser/webSocketFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { terminals } from '@testkit/modules/xterm'
import { fitsTo } from '@testkit/seed/features/designer/flowTerminal/terminalScreenProbe'
import {
  CLOSE_ROUTE, framesOf, session, signInAs,
} from '@testkit/seed/features/designer/flowTerminal/terminalFixtures'

let sockets: WebSocketFake
let observers: ResizeObserverFake
let closeRoute: RouteHandle
let target: HTMLElement

beforeEach(() => {
  signInAs(true)
  terminals.length = 0
  sockets = webSocketFake()
  observers = resizeObserverFake()
  closeRoute = apiFake.on(CLOSE_ROUTE, apiFake.ok(undefined, 204))
  // jsdom has no layout: every element is "drawn" 600 px wide, so the screen can be fitted.
  elementSize(HTMLElement.prototype, { width: 600 })
  target = document.createElement('div')
  target.setAttribute('data-test', 'fill-place')
  document.body.appendChild(target)
})

const q = (test: string, root: ParentNode = document) => root.querySelector<HTMLElement>(`[data-test="${test}"]`)
const screenOf = () => q('flow-terminal-screen')!

async function mountReady(props: Record<string, unknown> = {}) {
  const { wrapper } = await mountApp(FlowTerminalWindow, {
    props: {
      flowId: 'p.m.0001', title: '플로우 1', session: session(), position: 0, visible: true, focused: true, zIndex: 10,
      designer: false, fillTarget: target, ...props,
    },
  })
  await waitUntil(() => expect(terminals).toHaveLength(1))
  const socket = sockets.latest()
  socket.open()
  await settle(3)
  return { wrapper, socket, term: terminals[0] }
}

describe('FlowTerminalWindow — moving the same screen', () => {
  it('[⇲ To Designer] moves the screen into the Designer area: same Terminal, same WebSocket, fitted again with the new size sent', async () => {
    const { wrapper, socket, term } = await mountReady()
    const section = q('flow-terminal-window')!
    const screen = screenOf()
    expect(section.contains(screen)).toBe(true)
    expect(term.element).toBe(screen)
    expect(q('flow-terminal-to-designer', section)!.textContent).toContain('⇲')
    expect(q('flow-terminal-to-designer', section)!.textContent).toContain('디자이너로')
    q('flow-terminal-to-designer', section)!.click()
    expect(wrapper.emitted('designer')).toEqual([[true]])

    fitsTo(term, { cols: 180, rows: 44 })
    await wrapper.setProps({ designer: true })
    await settle(3)
    expect(target.contains(screen)).toBe(true)
    expect(term.element).toBe(screen)
    expect(section.style.display).toBe('none')
    expect(terminals).toHaveLength(1)
    expect(sockets.sockets).toHaveLength(1)
    expect(closeRoute.requests).toHaveLength(0)
    expect(framesOf(socket)).toContainEqual({ type: 'resize', cols: 180, rows: 44 })
    // The Designer title bar: the folder, [⇱ to modeless], [✕]. No Inspector | Terminal switch, no [Dock below] / [Undock].
    expect(q('flow-terminal-designer-cwd', target)!.textContent).toBe('C:/work/p/0001')
    expect(q('flow-terminal-to-modeless', target)!.textContent).toContain('⇱')
    expect(q('flow-terminal-to-modeless', target)!.textContent).toContain('모달리스로')
    expect(q('flow-terminal-designer-close', target)).not.toBeNull()
    expect(document.body.textContent).not.toContain('아래에 붙이기')
    expect(document.body.textContent).not.toContain('떼기')
  })

  it('follows the area\'s size while filling the Designer', async () => {
    const { socket, term } = await mountReady({ designer: true })
    fitsTo(term, { cols: 150, rows: 40 })
    observers.resize(screenOf(), { width: 900, height: 500 })
    await settle()
    expect(framesOf(socket)).toContainEqual({ type: 'resize', cols: 150, rows: 40 })
  })

  it('[⇱ To floating window] asks to float; floating again the screen is back in the window where it was', async () => {
    const { wrapper, term } = await mountReady({ designer: true })
    const screen = screenOf()
    expect(target.contains(screen)).toBe(true)
    const section = q('flow-terminal-window')!
    q('flow-terminal-to-modeless', target)!.click()
    expect(wrapper.emitted('designer')).toEqual([[false]])
    await wrapper.setProps({ designer: false })
    await settle(3)
    expect(section.contains(screen)).toBe(true)
    expect(target.contains(screen)).toBe(false)
    expect(term.element).toBe(screen)
    expect(section.style.display).not.toBe('none')
    expect(terminals).toHaveLength(1)
    expect(sockets.sockets).toHaveLength(1)
  })

  it('another Flow tab\'s filling terminal is not shown; [✕] in the Designer ends the session like the window\'s', async () => {
    const { wrapper } = await mountReady({ designer: true, visible: false })
    expect(q('flow-terminal-body', target)!.style.display).toBe('none')
    await wrapper.setProps({ visible: true })
    await settle()
    expect(q('flow-terminal-body', target)!.style.display).not.toBe('none')
    q('flow-terminal-designer-close', target)!.click()
    await settle(3)
    expect(closeRoute.requests.map((request) => request.path)).toEqual(['/api/v1/terminal/sessions/s1'])
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('[⇲ To Designer] is unavailable without an area to fill', async () => {
    await mountReady({ fillTarget: null })
    expect((q('flow-terminal-to-designer') as HTMLButtonElement).disabled).toBe(true)
  })
})
