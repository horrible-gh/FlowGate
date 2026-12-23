import { beforeEach, describe, expect, it } from 'vitest'
import FlowTerminalHost from '@/features/designer/flowTerminal/FlowTerminalHost.vue'
import FlowTerminalWindow from '@/features/designer/flowTerminal/FlowTerminalWindow.vue'
import { flowTerminalUi } from '@/features/designer/flowTerminal/state'
import { resetCapabilities } from '@shared/permissions/capabilities'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { networkError, serverError, serviceUnavailable } from '@testkit/network/httpErrors'
import { webSocketFake, type FakeWebSocket, type WebSocketFake } from '@testkit/browser/webSocketFake'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { terminals } from '@testkit/modules/xterm'
import { grantSystemAdmin } from '@testkit/seed/shared/permissions/capabilities'
import { FlowTerminalWindowStandIn } from '@testkit/seed/features/designer/flowTerminal/terminalWindowStandIn'
import {
  CLOSE_ROUTE, LIST_ROUTE, SESSIONS_ROUTE, STATUS_ROUTE, framesOf, liveShell, refusal, session, sessionEnded, signInAs,
  standinOf, standinsOf, status,
} from '@testkit/seed/features/designer/flowTerminal/terminalFixtures'

const TABS = [{ flowId: 'p.m.0001', name: '플로우 1' }, { flowId: 'p.m.0002', name: '플로우 2' }]
const RUNNING = status({ active_sessions: 1, flow_session_id: 's1' })

let sockets: WebSocketFake
let closeRoute: RouteHandle

beforeEach(() => {
  signInAs(true)
  terminals.length = 0
  sessionStorage.clear()
  sockets = webSocketFake()
  flowTerminalUi.status = null
  flowTerminalUi.openFlows = {}
  flowTerminalUi.currentOpen = false
  flowTerminalUi.open = null
  closeRoute = apiFake.on(CLOSE_ROUTE, apiFake.ok(undefined, 204))
  apiFake.on(STATUS_ROUTE, apiFake.ok(status()))
  // A request that gets no answer makes the shared client probe the connection; the probe succeeds here.
  apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
})

const q = (test: string) => document.body.querySelector<HTMLElement>(`[data-test="${test}"]`)
const click = (test: string) => q(test)!.click()
const screen = () => q('flow-terminal-screen')!
const dimmed = () => screen().classList.contains('is-lost')
const windowText = () => q('flow-terminal-window')!.textContent!.replace(/\s+/g, ' ').trim()
const replay = (socket: FakeWebSocket, data = '') => socket.receive(JSON.stringify({ type: 'replay', data }))
const inputsOf = (socket: FakeWebSocket) => framesOf(socket).filter((frame) => frame.type === 'input')

/** A connected window that has had its first `replay`. */
async function connectedWindow() {
  const { wrapper } = await mountApp(FlowTerminalWindow, {
    props: { flowId: 'p.m.0001', title: '플로우 1', session: session(), position: 0, visible: true, focused: true, zIndex: 10 },
  })
  await waitUntil(() => expect(terminals).toHaveLength(1))
  const socket = sockets.latest()
  socket.open()
  replay(socket)
  await settle(3)
  return { wrapper, socket, term: terminals[0] }
}

const mountHost = (stubbed = true) =>
  mountApp(FlowTerminalHost, {
    props: { flowId: 'p.m.0001', tabs: TABS },
    stubs: stubbed ? { FlowTerminalWindow: FlowTerminalWindowStandIn } : {},
  }).then(({ wrapper }) => wrapper)

describe('a lost connection', () => {
  it('asks for the same shell at once, without taking it over, and reconnects with the new ticket', async () => {
    const attach = apiFake.on(SESSIONS_ROUTE, apiFake.ok(session('s1')))
    const { socket, term } = await connectedWindow()
    socket.serverClose(1006)
    await waitUntil(() => expect(sockets.sockets).toHaveLength(2))
    expect(attach.requests).toHaveLength(1)
    expect(attach.requests[0].body).toEqual({
      flow_id: 'p.m.0001', cols: term.cols, rows: term.rows, session_id: 's1', take_over: false,
      client_id: sessionStorage.getItem('fg_terminal_client_id'),
    })
    expect(new URL(sockets.latest().url).searchParams.get('ticket')).toBe('t-s1')
    expect(q('flow-terminal-ended')).toBeNull()
  })

  it('tries again after 1, 2 and 4 seconds and then every 5 seconds, through network errors and 5xx', async () => {
    // The network error comes first: the clock then runs far enough for the shared client's own probe to finish.
    const attach = apiFake.on(SESSIONS_ROUTE, networkError(), serviceUnavailable(), serverError())
    const { socket } = await connectedWindow()
    const clock = fakeClock()
    socket.serverClose(1006)
    await settle(5)
    expect(attach.requests).toHaveLength(1)
    let sent = 1
    for (const wait of [1000, 2000, 4000, 5000, 5000]) {
      await clock.advance(wait - 1)
      await settle(3)
      expect(attach.requests).toHaveLength(sent)
      await clock.advance(1)
      await settle(5)
      sent += 1
      expect(attach.requests).toHaveLength(sent)
    }
  })

  it('tries at once when the browser goes online or the page is shown again', async () => {
    const attach = apiFake.on(SESSIONS_ROUTE, serverError())
    const { socket } = await connectedWindow()
    fakeClock()
    socket.serverClose(1006)
    await settle(5)
    expect(attach.requests).toHaveLength(1)
    window.dispatchEvent(new Event('online'))
    await settle(5)
    expect(attach.requests).toHaveLength(2)
    document.dispatchEvent(new Event('visibilitychange'))
    await settle(5)
    expect(attach.requests).toHaveLength(3)
  })

  it('only dims the screen: no words, no button, and typed keys are not sent', async () => {
    apiFake.on(SESSIONS_ROUTE, apiFake.hold().reply)
    const { socket, term } = await connectedWindow()
    const before = windowText()
    expect(dimmed()).toBe(false)
    socket.serverClose(1006)
    await settle(3)
    expect(dimmed()).toBe(true)
    expect(windowText()).toBe(before)
    expect(q('flow-terminal-connecting')).toBeNull()
    expect(q('flow-terminal-ended')).toBeNull()
    term.type('ls\r')
    expect(inputsOf(socket)).toEqual([])
  })

  it('redraws from replay and holds back what the screen "types" until that write is done', async () => {
    apiFake.on(SESSIONS_ROUTE, apiFake.ok(session('s1')))
    const { socket, term } = await connectedWindow()
    socket.serverClose(1006)
    await waitUntil(() => expect(sockets.sockets).toHaveLength(2))
    const next = sockets.latest()
    next.open()
    term.type('early')
    term.holdWrites = true
    term.cols = 111
    replay(next, 'old output\x1b[6n')
    next.receive(JSON.stringify({ type: 'output', data: 'new output' }))
    await settle()
    expect(dimmed()).toBe(false)
    expect(term.written.slice(-2)).toEqual(['\x1bcold output\x1b[6n', 'new output'])
    term.type('\x1b[1;1R') // the answer of xterm.js to the query in the old output
    expect(inputsOf(next)).toEqual([])
    term.finishWrites()
    expect(framesOf(next).at(-1)).toEqual({ type: 'resize', cols: 111, rows: term.rows })
    term.type('ls\r')
    expect(inputsOf(next)).toEqual([{ type: 'input', data: 'ls\r' }])
  })

  it('closes without words and without DELETE when another screen has the shell', async () => {
    apiFake.on(SESSIONS_ROUTE, refusal('terminal_session_in_use'))
    const { wrapper, socket } = await connectedWindow()
    socket.serverClose(1006)
    await waitUntil(() => expect(wrapper.emitted('close')).toHaveLength(1))
    expect(q('flow-terminal-ended')).toBeNull()
    expect(closeRoute.requests).toHaveLength(0)
  })

  it('closes the same way on `detached` and does not reconnect', async () => {
    const attach = apiFake.on(SESSIONS_ROUTE, apiFake.ok(session('s1')))
    const { wrapper, socket } = await connectedWindow()
    socket.receive(JSON.stringify({ type: 'detached' }))
    socket.serverClose()
    await settle(5)
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(attach.requests).toHaveLength(0)
    expect(sockets.sockets).toHaveLength(1)
    expect(closeRoute.requests).toHaveLength(0)
  })

  it('shows one line when the shell turns out to be over (server reboot)', async () => {
    apiFake.on(SESSIONS_ROUTE, sessionEnded('reboot'))
    const { socket } = await connectedWindow()
    socket.serverClose(1006)
    await waitUntil(() => expect(q('flow-terminal-ended')).not.toBeNull())
    expect(q('flow-terminal-ended')!.textContent!.replace(/\s+/g, '')).toBe('서버가재부팅되어셸이끝났습니다새로열기')
    expect(dimmed()).toBe(false)
  })

  it('sends no DELETE when the window is unmounted', async () => {
    const { wrapper, socket } = await connectedWindow()
    wrapper.unmount()
    await settle(3)
    expect(socket.closedBy).not.toBeNull()
    expect(closeRoute.requests).toHaveLength(0)
  })
})

describe('a running shell comes back with its Flow', () => {
  it('opens the window by itself, without taking the shell over or focusing it', async () => {
    apiFake.on(STATUS_ROUTE, apiFake.ok(RUNNING))
    const attach = apiFake.on(SESSIONS_ROUTE, apiFake.ok({ ...session('s1'), resumed: true }))
    const elsewhere = document.createElement('input')
    document.body.appendChild(elsewhere)
    elsewhere.focus()
    await mountHost(false)
    await waitUntil(() => expect(terminals).toHaveLength(1))
    await settle(3)
    expect(attach.requests.map((request) => request.body)).toEqual([expect.objectContaining({ flow_id: 'p.m.0001', take_over: false })])
    expect(attach.requests[0].body).not.toHaveProperty('session_id')
    expect(terminals[0].focusCount).toBe(0)
    expect(document.activeElement).toBe(elsewhere)
  })

  it('[Terminal] takes the shell over, and a reload keeps the same client_id', async () => {
    const attach = apiFake.on(SESSIONS_ROUTE, apiFake.ok(session('s1')))
    const first = await mountHost()
    flowTerminalUi.open!()
    await waitUntil(() => expect(standinsOf(first)).toHaveLength(1))
    first.unmount()
    apiFake.on(STATUS_ROUTE, apiFake.ok(RUNNING))
    const second = await mountHost()
    await waitUntil(() => expect(standinsOf(second)).toHaveLength(1))
    const [pressed, reloaded] = attach.requests.map((request) => request.body as { take_over: boolean; client_id: string })
    expect([pressed.take_over, reloaded.take_over]).toEqual([true, false])
    expect(reloaded.client_id).toBe(pressed.client_id)
    expect(pressed.client_id.length).toBeGreaterThan(0)
    expect(pressed.client_id.length).toBeLessThanOrEqual(64)
    expect(closeRoute.requests).toHaveLength(0)
  })

  it('[Terminal] pressed while the quiet request is out still takes the shell over', async () => {
    apiFake.on(STATUS_ROUTE, apiFake.ok(RUNNING))
    const held = apiFake.hold()
    const attach = apiFake.on(SESSIONS_ROUTE, held.reply, apiFake.ok(session('s1')))
    const w = await mountHost()
    await waitUntil(() => expect(attach.requests).toHaveLength(1))
    flowTerminalUi.open!()
    held.release({ kind: 'response', status: 409, data: { detail: { code: 'terminal_session_in_use' } } })
    await waitUntil(() => expect(standinsOf(w)).toHaveLength(1))
    expect((attach.requests[1].body as { take_over: boolean }).take_over).toBe(true)
  })

  it('does so again when the Flow tab is opened again', async () => {
    apiFake.on(STATUS_ROUTE, (request) => apiFake.ok(request.query.flow_id === 'p.m.0001' ? RUNNING : status()))
    apiFake.on(SESSIONS_ROUTE, apiFake.ok(session('s1')))
    const w = await mountHost()
    await waitUntil(() => expect(standinsOf(w)).toHaveLength(1))
    await w.setProps({ tabs: [TABS[1]], flowId: 'p.m.0002' })
    await settle(3)
    expect(standinsOf(w)).toHaveLength(0)
    await w.setProps({ tabs: TABS, flowId: 'p.m.0001' })
    await waitUntil(() => expect(standinOf(w, 'p.m.0001').exists()).toBe(true))
    expect(closeRoute.requests).toHaveLength(0)
  })

  it('waits for the permission answer that arrives after the Flow is open', async () => {
    apiFake.on(STATUS_ROUTE, apiFake.ok(RUNNING))
    apiFake.on(SESSIONS_ROUTE, apiFake.ok(session('s1')))
    resetCapabilities()
    const w = await mountHost()
    await settle(3)
    expect(standinsOf(w)).toHaveLength(0)
    grantSystemAdmin()
    await waitUntil(() => expect(standinsOf(w)).toHaveLength(1))
  })

  it('says nothing when another screen is connected to the shell', async () => {
    apiFake.on(STATUS_ROUTE, apiFake.ok(RUNNING))
    const attach = apiFake.on(SESSIONS_ROUTE, refusal('terminal_session_in_use'))
    const w = await mountHost()
    await waitUntil(() => expect(attach.requests).toHaveLength(1))
    const before = document.body.textContent
    await settle(5)
    expect(standinsOf(w)).toHaveLength(0)
    expect(document.body.textContent).toBe(before)
    expect(attach.requests).toHaveLength(1)
  })
})

describe('the three-shell list', () => {
  it('ends one shell and then opens the terminal', async () => {
    const open = apiFake.on(SESSIONS_ROUTE, refusal('terminal_session_limit'), apiFake.ok(session('s4')))
    const threeDaysAgo = new Date(Date.now() - 3 * 86400_000).toISOString()
    apiFake.on(LIST_ROUTE, apiFake.ok({
      max_sessions: 3,
      sessions: [liveShell('a', '플로우 A', { busy: true }), liveShell('b', '플로우 B', { busy: true }), liveShell('c', '플로우 C', { last_used_at: threeDaysAgo })],
    }))
    const w = await mountHost()
    flowTerminalUi.open!()
    await waitUntil(() => expect(q('flow-terminal-limit')).not.toBeNull())
    const rows = () => [...document.body.querySelectorAll<HTMLElement>('[data-test="flow-terminal-limit-row"]')]
    expect(rows().map((row) => row.querySelector('span')!.textContent)).toEqual(['실행 중', '실행 중', '3일 전 사용'])
    const openButton = () => q('flow-terminal-limit-open') as HTMLButtonElement
    expect(openButton().disabled).toBe(true)
    rows()[2].querySelector('button')!.click()
    await waitUntil(() => expect(rows()[2].querySelector('button')!.textContent!.trim()).toBe('끝남'))
    expect(closeRoute.requests.map((request) => request.path)).toEqual(['/api/v1/terminal/sessions/c'])
    expect(openButton().disabled).toBe(false)
    click('flow-terminal-limit-open')
    await waitUntil(() => expect(standinOf(w, 'p.m.0001').attributes('data-session')).toBe('s4'))
    expect(open.requests).toHaveLength(2)
    expect(q('flow-terminal-limit')).toBeNull()
  })
})
