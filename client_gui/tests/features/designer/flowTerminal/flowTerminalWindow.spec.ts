import { beforeEach, describe, expect, it } from 'vitest'
import FlowTerminalWindow from '@/features/designer/flowTerminal/FlowTerminalWindow.vue'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { webSocketFake, type WebSocketFake } from '@testkit/browser/webSocketFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { terminals } from '@testkit/modules/xterm'
import { httpError, notFound, serverError } from '@testkit/network/httpErrors'
import { CLOSE_ROUTE, framesOf, signInAs } from '@testkit/seed/features/designer/flowTerminal/terminalFixtures'

const HANGUL = '한글'
const SESSION = { session_id: 'ts_1', cwd: '/srv/flowgate/worktrees/p/0078', ticket: 'tk-123', ticket_expires_in: 30 }

let sockets: WebSocketFake
let closeRoute: RouteHandle

beforeEach(() => {
  signInAs(true)
  terminals.length = 0
  sockets = webSocketFake()
  closeRoute = apiFake.on(CLOSE_ROUTE, apiFake.ok(undefined, 204))
})

const q = (test: string) => document.body.querySelector<HTMLElement>(`[data-test="${test}"]`)

async function mountWindow() {
  const { wrapper } = await mountApp(FlowTerminalWindow, {
    props: { flowId: 'p.m.0078', title: '터미널 플로우', session: SESSION, position: 0, visible: true, focused: true, zIndex: 10 },
  })
  await waitUntil(() => expect(terminals).toHaveLength(1))
  await settle(3)
  return { wrapper, socket: sockets.latest(), term: terminals[0] }
}

describe('FlowTerminalWindow — connection and frames', () => {
  it('connects at once with only the one-time ticket in the address and shows the folder in the title bar', async () => {
    const { socket } = await mountWindow()
    expect(sockets.sockets).toHaveLength(1)
    const url = new URL(socket.url)
    expect(url.protocol).toMatch(/^wss?:$/)
    expect(url.pathname.endsWith('/api/v1/terminal/ws')).toBe(true)
    expect([...url.searchParams.keys()]).toEqual(['ticket'])
    expect(url.searchParams.get('ticket')).toBe('tk-123')
    expect(socket.url).not.toMatch(/token|bearer|authorization/i)
    expect(q('flow-terminal-cwd')!.textContent).toContain(SESSION.cwd)
    expect(q('flow-terminal-connecting')).not.toBeNull()
  })

  it('sends its real size on open and on every resize, and typed text as input frames', async () => {
    const { socket, term } = await mountWindow()
    socket.open()
    await settle(2)
    expect(q('flow-terminal-connecting')).toBeNull()
    expect(framesOf(socket)).toContainEqual({ type: 'resize', cols: term.cols, rows: term.rows })
    term.resize(120, 40)
    expect(framesOf(socket).at(-1)).toEqual({ type: 'resize', cols: 120, rows: 40 })
    term.type(`echo ${HANGUL}\r`)
    expect(framesOf(socket).at(-1)).toEqual({ type: 'input', data: `echo ${HANGUL}\r` })
  })

  it('writes output (Hangul included) to the screen and ignores frames outside the contract', async () => {
    const { socket, term } = await mountWindow()
    socket.open()
    socket.receive(JSON.stringify({ type: 'output', data: `${HANGUL}\r\n` }))
    socket.receive(JSON.stringify({ type: 'nonsense', data: 'x' }))
    expect(term.written).toEqual([`${HANGUL}\r\n`])
  })

  it('shows the card band while a card runs in the group and hides it when it stops', async () => {
    const { socket } = await mountWindow()
    socket.open()
    socket.receive(JSON.stringify({ type: 'card_running', value: true }))
    await settle()
    expect(q('flow-terminal-card-running')!.textContent).toBe('카드 실행 중 — 같은 폴더를 고치면 충돌할 수 있음')
    socket.receive(JSON.stringify({ type: 'card_running', value: false }))
    await settle()
    expect(q('flow-terminal-card-running')).toBeNull()
  })
})

describe('FlowTerminalWindow — close', () => {
  it('closes at once when nothing runs: DELETE once, socket closed, close emitted', async () => {
    const { wrapper, socket, term } = await mountWindow()
    socket.open()
    q('flow-terminal-close')!.click()
    await settle(3)
    expect(q('flow-terminal-confirm')).toBeNull()
    expect(closeRoute.requests.map((request) => request.path)).toEqual(['/api/v1/terminal/sessions/ts_1'])
    expect(socket.closedBy).not.toBeNull()
    expect(term.disposed).toBe(true)
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('asks once while a command runs; cancel keeps the session, confirm ends it', async () => {
    const { wrapper, socket } = await mountWindow()
    socket.open()
    socket.receive(JSON.stringify({ type: 'busy', value: true }))
    await settle()
    q('flow-terminal-close')!.click()
    await settle()
    // One line and two buttons, nothing else.
    expect(q('flow-terminal-confirm')!.textContent!.replace(/\s+/g, '')).toBe('실행중인명령이있습니다취소닫기')
    q('flow-terminal-confirm-cancel')!.click()
    await settle()
    expect(q('flow-terminal-confirm')).toBeNull()
    await settle(2)
    expect(closeRoute.requests).toHaveLength(0)
    expect(socket.closedBy).toBeNull()
    q('flow-terminal-close')!.click()
    await settle()
    q('flow-terminal-confirm-close')!.click()
    await settle(3)
    expect(closeRoute.requests).toHaveLength(1)
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('does not ask again once the command finished (busy false)', async () => {
    const { wrapper, socket } = await mountWindow()
    socket.open()
    socket.receive(JSON.stringify({ type: 'busy', value: true }))
    socket.receive(JSON.stringify({ type: 'busy', value: false }))
    await settle()
    q('flow-terminal-close')!.click()
    await settle(3)
    expect(q('flow-terminal-confirm')).toBeNull()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })
})

describe('FlowTerminalWindow — a failing [✕]', () => {
  it('keeps the window and the connection when the DELETE fails', async () => {
    closeRoute = apiFake.on(CLOSE_ROUTE, serverError())
    const { wrapper, socket, term } = await mountWindow()
    socket.open()
    q('flow-terminal-close')!.click()
    await waitUntil(() => expect(closeRoute.requests).toHaveLength(1))
    await settle(3)
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(socket.closedBy).toBeNull()
    expect(term.disposed).toBe(false)
  })

  it('takes a 404 as ended', async () => {
    closeRoute = apiFake.on(CLOSE_ROUTE, notFound())
    const { wrapper } = await mountWindow()
    q('flow-terminal-close')!.click()
    await waitUntil(() => expect(wrapper.emitted('close')).toHaveLength(1))
  })

  it('does not flash the ended screen for the exit frame its own DELETE causes', async () => {
    const held = apiFake.hold()
    closeRoute = apiFake.on(CLOSE_ROUTE, held.reply)
    const { wrapper, socket } = await mountWindow()
    socket.open()
    q('flow-terminal-close')!.click()
    await settle(2)
    socket.receive(JSON.stringify({ type: 'exit', reason: 'closed', code: null }))
    await settle()
    expect(q('flow-terminal-ended')).toBeNull()
    held.release(httpError(204))
    await settle(3)
    expect(wrapper.emitted('close')).toHaveLength(1)
  })
})

describe('FlowTerminalWindow — ended session', () => {
  it('shows one line and [Open new session], which asks for a new session; closing then sends no DELETE', async () => {
    const { wrapper, socket } = await mountWindow()
    socket.open()
    socket.receive(JSON.stringify({ type: 'exit', reason: 'closed', code: null }))
    await settle()
    const ended = q('flow-terminal-ended')!
    expect(ended.dataset.reason).toBe('closed')
    expect(ended.textContent!.replace(/\s+/g, '')).toBe('세션이끝났습니다새로열기')
    expect(socket.closedBy).not.toBeNull()
    q('flow-terminal-reopen')!.click()
    expect(wrapper.emitted('reopen')).toHaveLength(1)
    q('flow-terminal-close')!.click()
    await settle(3)
    expect(closeRoute.requests).toHaveLength(0)
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('shows the exit code of a shell that exited', async () => {
    const { socket } = await mountWindow()
    socket.open()
    socket.receive(JSON.stringify({ type: 'exit', reason: 'shell_exit', code: 3 }))
    await settle()
    expect(q('flow-terminal-ended')!.textContent).toContain('셸이 끝났습니다 · 종료 코드 3')
  })
})

describe('FlowTerminalWindow — a start failure', () => {
  it('a shell that could not start shows the server message (pywinpty missing → pip install hint)', async () => {
    const { socket } = await mountWindow()
    socket.open()
    socket.receive(JSON.stringify({
      type: 'exit', reason: 'error', code: null,
      message: 'The Windows terminal component (pywinpty) is not installed. Run `pip install -r server/requirements.txt` on the server and restart it.',
    }))
    await settle()
    expect(q('flow-terminal-ended')!.dataset.reason).toBe('error')
    expect(q('flow-terminal-ended')!.textContent).toContain('오류로 끝났습니다')
    expect(q('flow-terminal-ended-message')!.textContent).toContain('pip install -r server/requirements.txt')
  })
})
