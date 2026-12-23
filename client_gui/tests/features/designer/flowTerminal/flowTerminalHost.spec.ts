import { beforeEach, describe, expect, it } from 'vitest'
import FlowTerminalHost from '@/features/designer/flowTerminal/FlowTerminalHost.vue'
import { flowTerminalUi } from '@/features/designer/flowTerminal/state'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { FlowTerminalWindowStandIn } from '@testkit/seed/features/designer/flowTerminal/terminalWindowStandIn'
import {
  CLOSE_ROUTE, LIST_ROUTE, SESSIONS_ROUTE, STATUS_ROUTE, liveShell, refusal, session, signInAs, standinOf, standinsOf, status,
} from '@testkit/seed/features/designer/flowTerminal/terminalFixtures'

const TABS = [{ flowId: 'p.m.0001', name: '플로우 1' }, { flowId: 'p.m.0002', name: '플로우 2' }]

let statusRead: RouteHandle

beforeEach(() => {
  signInAs(true)
  flowTerminalUi.status = null
  flowTerminalUi.openFlows = {}
  flowTerminalUi.currentOpen = false
  flowTerminalUi.open = null
  statusRead = apiFake.on(STATUS_ROUTE, apiFake.ok(status()))
})

const mountHost = (props: Record<string, unknown> = {}) =>
  mountApp(FlowTerminalHost, {
    props: { flowId: 'p.m.0001', tabs: TABS, ...props },
    stubs: { FlowTerminalWindow: FlowTerminalWindowStandIn },
  }).then(({ wrapper }) => wrapper)

describe('terminal Host', () => {
  it('reads GET /terminal/status of the open Flow for an admin, and never for a non-admin', async () => {
    const w = await mountHost()
    await waitUntil(() => expect(flowTerminalUi.status).toEqual(status()))
    expect(statusRead.requests.map((request) => request.query.flow_id)).toEqual(['p.m.0001'])
    w.unmount()
    const before = statusRead.requests.length
    signInAs(false)
    await mountHost()
    await settle(3)
    expect(statusRead.requests).toHaveLength(before)
    expect(flowTerminalUi.status).toBeNull()
  })

  it('a failed status read hides the button (status null)', async () => {
    apiFake.on(STATUS_ROUTE, notFound())
    await mountHost()
    await settle(3)
    expect(flowTerminalUi.status).toBeNull()
  })

  it('opens one window per Flow, marks its tab, keeps it hidden on another tab and brings it back', async () => {
    const open = apiFake.on(SESSIONS_ROUTE, apiFake.ok(session()))
    const w = await mountHost()
    flowTerminalUi.open!()
    await waitUntil(() => expect(standinsOf(w)).toHaveLength(1))
    expect(open.requests).toHaveLength(1)
    expect(open.requests[0].body).toMatchObject({ flow_id: 'p.m.0001' })
    expect(standinOf(w, 'p.m.0001').attributes('data-session')).toBe('s1')
    expect(flowTerminalUi.openFlows).toEqual({ 'p.m.0001': true })
    expect(flowTerminalUi.currentOpen).toBe(true)
    // Pressing again brings the same window up: no second session.
    flowTerminalUi.open!()
    await settle(3)
    expect(open.requests).toHaveLength(1)
    expect(standinsOf(w)).toHaveLength(1)
    // Another tab: the window stays (hidden), the tab keeps its mark, the button is not lit.
    await w.setProps({ flowId: 'p.m.0002' })
    await settle(3)
    expect(standinOf(w, 'p.m.0001').attributes('data-visible')).toBe('false')
    expect(flowTerminalUi.openFlows).toEqual({ 'p.m.0001': true })
    expect(flowTerminalUi.currentOpen).toBe(false)
    await w.setProps({ flowId: 'p.m.0001' })
    await settle(3)
    expect(standinOf(w, 'p.m.0001').attributes('data-visible')).toBe('true')
    expect(flowTerminalUi.currentOpen).toBe(true)
  })

  it('closing the window removes the tab mark; closing the Flow tab removes its window', async () => {
    apiFake.on(SESSIONS_ROUTE, apiFake.ok(session()))
    const closed = apiFake.on(CLOSE_ROUTE, apiFake.ok(undefined, 204))
    const w = await mountHost()
    flowTerminalUi.open!()
    await waitUntil(() => expect(standinsOf(w)).toHaveLength(1))
    standinOf(w, 'p.m.0001').get('[data-test="standin-close"]').trigger('click')
    await settle(3)
    expect(standinsOf(w)).toHaveLength(0)
    expect(flowTerminalUi.openFlows).toEqual({})
    flowTerminalUi.open!()
    await waitUntil(() => expect(standinsOf(w)).toHaveLength(1))
    await w.setProps({ tabs: [TABS[1]], flowId: 'p.m.0002' })
    await settle(3)
    expect(standinsOf(w)).toHaveLength(0)
    expect(flowTerminalUi.openFlows).toEqual({})
    expect(closed.requests).toHaveLength(0) // the shell goes on
  })

  it('lists the live shells when the server refuses a fourth one', async () => {
    apiFake.on(STATUS_ROUTE, apiFake.ok(status({ active_sessions: 3 })))
    apiFake.on(SESSIONS_ROUTE, refusal('terminal_session_limit'))
    apiFake.on(LIST_ROUTE, apiFake.ok({ max_sessions: 3, sessions: [liveShell('a', '플로우 A'), liveShell('b', '플로우 B'), liveShell('c', '플로우 C')] }))
    const w = await mountHost()
    flowTerminalUi.open!()
    await waitUntil(() => expect(document.body.textContent).toContain('터미널은 3개까지 열 수 있습니다'))
    expect(document.body.querySelectorAll('[data-test="flow-terminal-limit-row"]')).toHaveLength(3)
    expect(document.body.textContent).not.toContain('다른 탭의 터미널을 닫아 주세요')
    expect(standinsOf(w)).toHaveLength(0)
    expect(flowTerminalUi.openFlows).toEqual({})
    document.body.querySelector<HTMLButtonElement>('[data-test="flow-terminal-limit-cancel"]')!.click()
    await settle(3)
    expect(document.body.querySelector('[data-test="flow-terminal-limit"]')).toBeNull()
  })

  it('says the working folder is missing (not a generic retry) when the server answers terminal_cwd_unavailable', async () => {
    apiFake.on(SESSIONS_ROUTE, refusal('terminal_cwd_unavailable'))
    const w = await mountHost()
    flowTerminalUi.open!()
    await waitUntil(() => expect(document.body.textContent).toContain('이 플로우의 작업 폴더가 서버에 없습니다'))
    expect(standinsOf(w)).toHaveLength(0)
    expect(document.body.textContent).not.toContain('다시 시도해 주세요')
  })

  it('[Open new session] starts a new session for the same Flow', async () => {
    const open = apiFake.on(SESSIONS_ROUTE, apiFake.ok(session('s1')), apiFake.ok(session('s2')))
    const w = await mountHost()
    flowTerminalUi.open!()
    await waitUntil(() => expect(standinsOf(w)).toHaveLength(1))
    standinOf(w, 'p.m.0001').get('[data-test="standin-reopen"]').trigger('click')
    await waitUntil(() => expect(standinOf(w, 'p.m.0001').attributes('data-session')).toBe('s2'))
    expect(open.requests).toHaveLength(2)
    expect(standinsOf(w)).toHaveLength(1)
  })

  it('clears the shared state on unmount (sign-out / another Project)', async () => {
    apiFake.on(SESSIONS_ROUTE, apiFake.ok(session()))
    apiFake.on(CLOSE_ROUTE, apiFake.ok(undefined, 204))
    const w = await mountHost()
    flowTerminalUi.open!()
    await waitUntil(() => expect(standinsOf(w)).toHaveLength(1))
    w.unmount()
    expect(flowTerminalUi).toMatchObject({ status: null, openFlows: {}, currentOpen: false, open: null })
  })
})
