import { beforeEach, describe, expect, it } from 'vitest'
import FlowTerminalHost from '@/features/designer/flowTerminal/FlowTerminalHost.vue'
import { flowTerminalUi } from '@/features/designer/flowTerminal/state'
import { createTerminalPlaceState, forgetFlow, isDesignerNow, toDesigner, toModeless } from '@/features/designer/flowTerminal/dock'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { FlowTerminalWindowStandIn, standInReveals } from '@testkit/seed/features/designer/flowTerminal/terminalWindowStandIn'
import {
  CLOSE_ROUTE, SESSIONS_ROUTE, STATUS_ROUTE, session, signInAs, standinOf, standinsOf, status,
} from '@testkit/seed/features/designer/flowTerminal/terminalFixtures'

const TABS = [{ flowId: 'p.m.0001', name: '플로우 1' }, { flowId: 'p.m.0002', name: '플로우 2' }]

let target: HTMLElement
let closeRoute: RouteHandle

beforeEach(() => {
  signInAs(true)
  flowTerminalUi.status = null
  flowTerminalUi.openFlows = {}
  flowTerminalUi.currentOpen = false
  flowTerminalUi.open = null
  standInReveals.length = 0
  apiFake.on(STATUS_ROUTE, apiFake.ok(status()))
  closeRoute = apiFake.on(CLOSE_ROUTE, apiFake.ok(undefined, 204))
  // jsdom has no layout: the Designer area is a plain element.
  target = document.createElement('div')
  target.setAttribute('data-test', 'fill-place')
  document.body.appendChild(target)
})

const mountHost = (props: Record<string, unknown> = {}) =>
  mountApp(FlowTerminalHost, {
    props: { flowId: 'p.m.0001', tabs: TABS, fillTarget: target, ...props },
    stubs: { FlowTerminalWindow: FlowTerminalWindowStandIn },
  }).then(({ wrapper }) => wrapper)

const host = (w: Awaited<ReturnType<typeof mountHost>>) =>
  exposed<{ designerActive: (flowId: string | null) => boolean }>(w)

/** Opens the open Flow's terminal and waits until its stand-in is drawn. */
async function openTerminal(w: Awaited<ReturnType<typeof mountHost>>, flowId = 'p.m.0001'): Promise<void> {
  flowTerminalUi.open!()
  await waitUntil(() => expect(standinOf(w, flowId).exists()).toBe(true))
}

describe('place state (dock.ts)', () => {
  it('opens floating, fills the Designer, goes back to modeless, forgets a closed Flow', () => {
    const state = createTerminalPlaceState()
    expect(isDesignerNow(state, 'a', true, true)).toBe(false)
    toDesigner(state, 'a')
    expect(isDesignerNow(state, 'a', true, true)).toBe(true)
    expect(isDesignerNow(state, 'a', true, false)).toBe(false) // no area to fill: floating
    expect(isDesignerNow(state, 'a', false, true)).toBe(false) // no terminal: nothing to draw
    expect(isDesignerNow(state, 'b', true, true)).toBe(false) // per Flow
    expect(isDesignerNow(state, null, true, true)).toBe(false)
    toModeless(state, 'a')
    expect(isDesignerNow(state, 'a', true, true)).toBe(false)
    toDesigner(state, 'c')
    forgetFlow(state, 'c')
    expect(state.designer).toEqual({})
  })
})

describe('terminal Host — modeless and Designer', () => {
  it('first opens modeless; [⇲ To Designer] fills the Designer with the same session; [⇱ To floating window] floats it again', async () => {
    const open = apiFake.on(SESSIONS_ROUTE, apiFake.ok(session()))
    const w = await mountHost()
    await openTerminal(w)
    expect(standinOf(w, 'p.m.0001').attributes('data-designer')).toBe('false')
    expect(host(w).designerActive('p.m.0001')).toBe(false)
    standinOf(w, 'p.m.0001').get('[data-test="standin-designer-on"]').trigger('click')
    await settle(3)
    expect(standinOf(w, 'p.m.0001').attributes('data-designer')).toBe('true')
    expect(standinOf(w, 'p.m.0001').attributes('data-session')).toBe('s1')
    expect(host(w).designerActive('p.m.0001')).toBe(true)
    expect(open.requests).toHaveLength(1)
    // The `>_` mark and the lit button are the same as for a floating window.
    expect(flowTerminalUi.openFlows).toEqual({ 'p.m.0001': true })
    expect(flowTerminalUi.currentOpen).toBe(true)
    standinOf(w, 'p.m.0001').get('[data-test="standin-designer-off"]').trigger('click')
    await settle(3)
    expect(standinOf(w, 'p.m.0001').attributes('data-designer')).toBe('false')
    expect(host(w).designerActive('p.m.0001')).toBe(false)
    expect(open.requests).toHaveLength(1)
    expect(closeRoute.requests).toHaveLength(0)
  })

  it('the toolbar terminal button in Designer mode gives the filling terminal the keyboard, with no new session', async () => {
    const open = apiFake.on(SESSIONS_ROUTE, apiFake.ok(session()))
    const w = await mountHost()
    await openTerminal(w)
    standinOf(w, 'p.m.0001').get('[data-test="standin-designer-on"]').trigger('click')
    await settle(3)
    standInReveals.length = 0
    flowTerminalUi.open!()
    await settle(3)
    expect(standInReveals).toEqual(['p.m.0001'])
    expect(standinOf(w, 'p.m.0001').attributes('data-designer')).toBe('true')
    expect(open.requests).toHaveLength(1)
  })

  it('keeps each Flow\'s place: one filling the Designer, one floating, across Flow tabs', async () => {
    apiFake.on(SESSIONS_ROUTE, apiFake.ok(session('s1')), apiFake.ok(session('s2')))
    const w = await mountHost()
    await openTerminal(w)
    standinOf(w, 'p.m.0001').get('[data-test="standin-designer-on"]').trigger('click')
    await settle(3)
    await w.setProps({ flowId: 'p.m.0002' })
    await settle(3)
    // The other Flow shows its own screen: nothing fills its Designer.
    expect(host(w).designerActive('p.m.0002')).toBe(false)
    await openTerminal(w, 'p.m.0002')
    expect(standinOf(w, 'p.m.0002').attributes('data-designer')).toBe('false')
    expect(standinOf(w, 'p.m.0001').attributes('data-designer')).toBe('true')
    expect(standinOf(w, 'p.m.0001').attributes('data-visible')).toBe('false')
    await w.setProps({ flowId: 'p.m.0001' })
    await settle(3)
    expect(standinOf(w, 'p.m.0001').attributes('data-visible')).toBe('true')
    expect(host(w).designerActive('p.m.0001')).toBe(true)
    expect(standinOf(w, 'p.m.0002').attributes('data-designer')).toBe('false')
  })

  it('[Open new session] in Designer mode keeps the place; [✕] brings the Designer back and the next one opens modeless', async () => {
    apiFake.on(SESSIONS_ROUTE, apiFake.ok(session('s1')), apiFake.ok(session('s2')), apiFake.ok(session('s3')))
    const w = await mountHost()
    await openTerminal(w)
    standinOf(w, 'p.m.0001').get('[data-test="standin-designer-on"]').trigger('click')
    await settle(3)
    standinOf(w, 'p.m.0001').get('[data-test="standin-reopen"]').trigger('click')
    await waitUntil(() => expect(standinOf(w, 'p.m.0001').attributes('data-session')).toBe('s2'))
    expect(standinOf(w, 'p.m.0001').attributes('data-designer')).toBe('true')
    standinOf(w, 'p.m.0001').get('[data-test="standin-close"]').trigger('click')
    await settle(3)
    expect(standinOf(w, 'p.m.0001').exists()).toBe(false)
    expect(host(w).designerActive('p.m.0001')).toBe(false) // Canvas · Inspector · Minimap are back
    flowTerminalUi.open!()
    await waitUntil(() => expect(standinOf(w, 'p.m.0001').attributes('data-session')).toBe('s3'))
    expect(standinOf(w, 'p.m.0001').attributes('data-designer')).toBe('false')
  })

  it('a closed Flow tab takes its filling terminal away and forgets the place', async () => {
    apiFake.on(SESSIONS_ROUTE, apiFake.ok(session('s1')), apiFake.ok(session('s2')))
    const w = await mountHost()
    await openTerminal(w)
    standinOf(w, 'p.m.0001').get('[data-test="standin-designer-on"]').trigger('click')
    await settle(3)
    await w.setProps({ tabs: [TABS[1]], flowId: 'p.m.0002' })
    await settle(3)
    expect(standinOf(w, 'p.m.0001').exists()).toBe(false)
    expect(host(w).designerActive('p.m.0001')).toBe(false)
    expect(flowTerminalUi.openFlows).toEqual({})
    await w.setProps({ tabs: TABS, flowId: 'p.m.0001' })
    await settle(3)
    await openTerminal(w)
    expect(standinOf(w, 'p.m.0001').attributes('data-designer')).toBe('false')
  })

  it('a terminal closed in Designer mode gives the Designer back', async () => {
    const open = apiFake.on(SESSIONS_ROUTE, apiFake.ok(session()))
    const w = await mountHost()
    await openTerminal(w)
    expect(standinOf(w, 'p.m.0001').attributes('data-session')).toBe('s1')
    standinOf(w, 'p.m.0001').get('[data-test="standin-designer-on"]').trigger('click')
    await settle(3)
    standinOf(w, 'p.m.0001').get('[data-test="standin-close"]').trigger('click')
    await settle(3)
    expect(standinOf(w, 'p.m.0001').exists()).toBe(false)
    expect(host(w).designerActive('p.m.0001')).toBe(false)
    expect(standinsOf(w)).toHaveLength(0)
    expect(open.requests).toHaveLength(1)
  })

  it('without an area to fill it stays modeless', async () => {
    const openRoute = apiFake.on(SESSIONS_ROUTE, apiFake.ok(session()))
    const w = await mountHost({ fillTarget: null })
    await openTerminal(w)
    standinOf(w, 'p.m.0001').get('[data-test="standin-designer-on"]').trigger('click')
    await settle(3)
    expect(openRoute.requests).toHaveLength(1)
    expect(standinOf(w, 'p.m.0001').attributes('data-designer')).toBe('false')
    expect(host(w).designerActive('p.m.0001')).toBe(false)
  })
})
