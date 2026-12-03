/** flowgate.v02test.0119 (터미널 끝 줄): xterm.js sizes its scroll area from the screen's height, which reads 0 while the
 *  screen is not shown (on the taskbar, another Flow tab, moving into / out of the Designer area). Output that came
 *  meanwhile left the area one screen short, so scrolling to the end stopped above the last lines until the window was
 *  resized. Each time the screen is shown again the window fits it and has xterm.js measure the scroll area and draw
 *  every row once more; a plain size change of a screen that stayed on the page does not. */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const xterm = vi.hoisted(() => ({ terminals: [] as any[], fits: 0 }))

vi.mock('@/features/designer/flowTerminal/api', async (original) => ({
  ...(await original<typeof import('@/features/designer/flowTerminal/api')>()),
  closeTerminalSession: vi.fn(async () => {}),
}))
vi.mock('@xterm/xterm/css/xterm.css', () => ({}))
vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    cols = 97
    rows = 31
    refreshed: [number, number][] = []
    synced: unknown[] = []
    measured = 0
    _core = {
      viewport: { syncScrollArea: (immediate?: boolean) => { this.synced.push(immediate) } },
      _charSizeService: { measure: () => { this.measured++ } },
    }
    constructor() { xterm.terminals.push(this) }
    loadAddon() {}
    open() {}
    attachCustomKeyEventHandler() {}
    onData() {}
    onResize() {}
    write() {}
    focus() {}
    refresh(start: number, end: number) { this.refreshed.push([start, end]) }
    dispose() {}
  },
}))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit() { xterm.fits++ } } }))

class FakeSocket {
  static OPEN = 1
  readyState = FakeSocket.OPEN
  onopen: (() => void) | null = null
  onmessage: ((event: { data: unknown }) => void) | null = null
  onclose: (() => void) | null = null
  constructor(public url: string) {}
  send() {}
  close() {}
}
class FakeResizeObserver {
  static all: FakeResizeObserver[] = []
  constructor(public tick: () => void) { FakeResizeObserver.all.push(this) }
  observe() {}
  disconnect() {}
}

import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import FlowTerminalWindow from '@/features/designer/flowTerminal/FlowTerminalWindow.vue'

registerAppMessages(i18n)

const SESSION = { session_id: 'ts_1', cwd: '/srv/flowgate/worktrees/p/0119', ticket: 'tk-1', ticket_expires_in: 30 }
const mounted: VueWrapper<any>[] = []
const minimizeButton = () => document.body.querySelector<HTMLButtonElement>('[data-test="flow-terminal-minimize"]')!
/** What the screen element measures: 0 = not shown. */
let screenWidth = 800

async function terminal(props: Record<string, unknown> = {}) {
  const wrapper = mount(FlowTerminalWindow, {
    props: { flowId: 'p.m.0119', title: 'F119', session: SESSION, position: 0, visible: true, focused: true, zIndex: 10, ...props },
    global: { plugins: [i18n] },
    attachTo: document.body,
  })
  mounted.push(wrapper)
  await vi.waitFor(() => expect(xterm.terminals).toHaveLength(1))
  await flushPromises()
  const term = xterm.terminals[0]
  // The first fit of a new screen counts as "shown": start each case from a clean count.
  term.refreshed.length = 0
  term.synced.length = 0
  return { wrapper, term }
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  xterm.terminals.length = 0
  xterm.fits = 0
  screenWidth = 800
  FakeResizeObserver.all.length = 0
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.stubGlobal('ResizeObserver', FakeResizeObserver)
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockImplementation(() => screenWidth)
})
afterEach(() => {
  mounted.splice(0).reverse().forEach(w => w.unmount())
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('FlowTerminalWindow — the last lines after the screen was not shown (F119)', () => {
  it('restored from minimized, the scroll area is measured again and every row is drawn', async () => {
    const { term } = await terminal()
    minimizeButton().click()
    await flushPromises()
    expect(term.synced).toEqual([])
    minimizeButton().click()
    await flushPromises()
    expect(term.synced).toEqual([true])
    expect(term.refreshed).toEqual([[0, 30]])
  })

  it('back on its Flow tab the same happens, and nothing is drawn while the tab is away', async () => {
    const { wrapper, term } = await terminal()
    await wrapper.setProps({ visible: false })
    await flushPromises()
    screenWidth = 0
    FakeResizeObserver.all[0].tick()      // the screen left the page
    expect(term.synced).toEqual([])
    screenWidth = 800
    await wrapper.setProps({ visible: true })
    await flushPromises()
    expect(term.synced).toEqual([true])
    expect(term.refreshed).toEqual([[0, 30]])
  })

  it('moved into the Designer area and back, each move measures and draws again', async () => {
    const { wrapper, term } = await terminal()
    const fill = document.createElement('div')
    document.body.appendChild(fill)
    await wrapper.setProps({ designer: true, fillTarget: fill })
    await flushPromises()
    expect(term.synced).toEqual([true])
    await wrapper.setProps({ designer: false })
    await flushPromises()
    expect(term.synced).toEqual([true, true])
    expect(term.refreshed).toEqual([[0, 30], [0, 30]])
  })

  it('a screen that only becomes measurable later is caught by the size observer', async () => {
    const { term } = await terminal()
    screenWidth = 0
    FakeResizeObserver.all[0].tick()      // hidden: nothing to fit
    expect(term.synced).toEqual([])
    screenWidth = 800
    FakeResizeObserver.all[0].tick()      // shown again without any prop changing
    expect(term.synced).toEqual([true])
    expect(term.refreshed).toEqual([[0, 30]])
  })

  it('a size change of a screen that stayed on the page only fits', async () => {
    const { term } = await terminal()
    const fits = xterm.fits
    FakeResizeObserver.all[0].tick()
    FakeResizeObserver.all[0].tick()
    expect(xterm.fits).toBe(fits + 2)
    expect(term.synced).toEqual([])
    expect(term.refreshed).toEqual([])
  })

  it('an xterm.js without the inner scroll area call still draws the rows again', async () => {
    const { term } = await terminal()
    term._core = undefined
    minimizeButton().click()
    await flushPromises()
    minimizeButton().click()
    await flushPromises()
    expect(term.refreshed).toEqual([[0, 30]])
  })
})
