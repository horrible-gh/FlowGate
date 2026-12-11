import { beforeEach, describe, expect, it } from 'vitest'
import FlowTerminalWindow from '@/features/designer/flowTerminal/FlowTerminalWindow.vue'
import { apiFake } from '@testkit/network/apiFake'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake, type ResizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { webSocketFake } from '@testkit/browser/webSocketFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { terminals } from '@testkit/modules/xterm'
import { fitAddonOf, probeScreen } from '@testkit/seed/features/designer/flowTerminal/terminalScreenProbe'
import { CLOSE_ROUTE, signInAs } from '@testkit/seed/features/designer/flowTerminal/terminalFixtures'

const SESSION = { session_id: 'ts_1', cwd: '/srv/flowgate/worktrees/p/0119', ticket: 'tk-1', ticket_expires_in: 30 }

let observers: ResizeObserverFake

/** What the screen element measures: 0 = not shown. */
function setScreenWidth(width: number): void {
  elementSize(HTMLElement.prototype, { width })
}

const q = (test: string) => document.body.querySelector<HTMLElement>(`[data-test="${test}"]`)!
const minimizeButton = () => q('flow-terminal-minimize')
const screenOf = () => q('flow-terminal-screen')

beforeEach(() => {
  signInAs(true)
  apiFake.on(CLOSE_ROUTE, apiFake.ok(undefined, 204))
  terminals.length = 0
  webSocketFake()
  observers = resizeObserverFake()
  setScreenWidth(800)
})

/** Mounts a window and starts the probe after the screen's first fit, so each case counts from a clean state. */
async function terminal(props: Record<string, unknown> = {}) {
  const { wrapper } = await mountApp(FlowTerminalWindow, {
    props: { flowId: 'p.m.0119', title: '터미널 플로우', session: SESSION, position: 0, visible: true, focused: true, zIndex: 10, ...props },
  })
  await waitUntil(() => expect(terminals).toHaveLength(1))
  await settle(2)
  const term = terminals[0]
  const probe = probeScreen(term)
  probe.reset()
  return { wrapper, term, probe }
}

describe('FlowTerminalWindow — the last lines after the screen was not shown', () => {
  it('restored from minimized, the scroll area is measured again and every row is drawn', async () => {
    const { term, probe } = await terminal()
    minimizeButton().click()
    await settle(2)
    expect(probe.synced).toEqual([])
    minimizeButton().click()
    await settle(2)
    expect(probe.synced).toEqual([true])
    expect(probe.refreshed).toEqual([[0, term.rows - 1]])
  })

  it('back on its Flow tab the same happens, and nothing is drawn while the tab is away', async () => {
    const { wrapper, term, probe } = await terminal()
    await wrapper.setProps({ visible: false })
    await settle(2)
    setScreenWidth(0)
    observers.resize(screenOf(), { width: 0, height: 0 }) // the screen left the page
    expect(probe.synced).toEqual([])
    setScreenWidth(800)
    await wrapper.setProps({ visible: true })
    await settle(2)
    expect(probe.synced).toEqual([true])
    expect(probe.refreshed).toEqual([[0, term.rows - 1]])
  })

  it('moved into the Designer area and back, each move measures and draws again', async () => {
    const { wrapper, term, probe } = await terminal()
    const fill = document.createElement('div')
    document.body.appendChild(fill)
    await wrapper.setProps({ designer: true, fillTarget: fill })
    await settle(2)
    expect(probe.synced).toEqual([true])
    await wrapper.setProps({ designer: false })
    await settle(2)
    expect(probe.synced).toEqual([true, true])
    expect(probe.refreshed).toEqual([[0, term.rows - 1], [0, term.rows - 1]])
  })

  it('a screen that only becomes measurable later is caught by the size observer', async () => {
    const { term, probe } = await terminal()
    setScreenWidth(0)
    observers.resize(screenOf(), { width: 0, height: 0 }) // hidden: nothing to fit
    expect(probe.synced).toEqual([])
    setScreenWidth(800)
    observers.resize(screenOf(), { width: 800, height: 400 }) // shown again without any prop changing
    expect(probe.synced).toEqual([true])
    expect(probe.refreshed).toEqual([[0, term.rows - 1]])
  })

  it('a size change of a screen that stayed on the page only fits', async () => {
    const { probe } = await terminal()
    const addon = fitAddonOf(terminals[0])
    const fits = addon.fitCalls
    observers.resize(screenOf(), { width: 800, height: 400 })
    observers.resize(screenOf(), { width: 800, height: 400 })
    expect(addon.fitCalls).toBe(fits + 2)
    expect(probe.synced).toEqual([])
    expect(probe.refreshed).toEqual([])
  })

  it('an xterm.js without the inner scroll area call still draws the rows again', async () => {
    const { term, probe } = await terminal()
    probe.dropScrollArea()
    minimizeButton().click()
    await settle(2)
    minimizeButton().click()
    await settle(2)
    expect(probe.refreshed).toEqual([[0, term.rows - 1]])
  })
})
