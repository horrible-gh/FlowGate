import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setDeviceView, useDevice } from '@/core/device'
import { LOGIN_TOOLS, forgetTool } from '@/features/settings/toolLogin'
import ToolLoginWindows from '@/features/settings/ToolLoginWindows.vue'
import SystemToolsSettingsView from '@/features/settings/views/SystemToolsSettingsView.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { pointerFake } from '@testkit/browser/pointerFake'
import { resizeObserverFake, type ResizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { viewportSize } from '@testkit/browser/viewportSize'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { drag } from '@testkit/seed/components/ui/mouseDrag'
import { LOGIN_CANCEL, LOGIN_START, installedCli, loginWire, serveTools, toolsWire } from '@testkit/seed/features/settings/views/toolsReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// Where the login windows of Claude, Codex and Gemini open and how big they are: under the row of the tool and as high as their
// content on a wide screen, the whole screen on a phone and in a narrow window.

type Tool = 'claude' | 'codex' | 'gemini'

const FRAME = 40
const page = new DOMWrapper(document.body)
const content = (tool: Tool) => page.get(`[data-login="${tool}"]`).element
const panel = (tool: Tool) => content(tool).closest('.ui-modeless-panel') as HTMLElement
const part = (tool: Tool, name: string) => panel(tool).querySelector<HTMLElement>(`.ui-modeless-${name}`)!
const place = (tool: Tool) => (['left', 'top', 'width', 'height'] as const).map((side) => panel(tool).style[side])

let observers: ResizeObserverFake

/** The content is laid out with this height; the title bar and the borders take FRAME more. */
async function layOut(tool: Tool, height: number) {
  elementSize(panel(tool), { height: 300 })
  elementSize(content(tool).parentElement!, { height: 300 - FRAME })
  elementSize(content(tool), { width: 360, height })
  observers.resize(content(tool), { width: 360, height })
  await settle(2)
}

async function resizeScreen(width: number, height: number) {
  viewportSize(width, height)
  window.dispatchEvent(new Event('resize'))
  await settle(2)
}

/** The rows of the three end 58 px apart, at 1100 px from the left. */
async function openScreen(claudeBottom = 352): Promise<VueWrapper> {
  serveTools(toolsWire({ claude: installedCli('claude'), codex: installedCli('codex'), gemini: installedCli('gemini') }))
  apiFake.on(LOGIN_START, (request) => apiFake.ok(loginWire((request.body as { tool: Tool }).tool, 'waiting')))
  apiFake.on(LOGIN_CANCEL, apiFake.ok(loginWire('codex', 'cancelled')))
  await mountApp(ToolLoginWindows)
  const { wrapper } = await mountApp(SystemToolsSettingsView, {
    route: '/', stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsIcon: true },
  })
  await waitUntil(() => wrapper.find('[data-tool="codex"]').exists())
  LOGIN_TOOLS.forEach((tool, index) => {
    elementSize(wrapper.get(`[data-tool="${tool}"]`).element, { left: 300, top: claudeBottom - 58 + index * 58, width: 800, height: 58 })
  })
  return wrapper
}

async function logIn(w: VueWrapper, tool: Tool) {
  const row = w.get(`[data-tool="${tool}"]`)
  if (!row.find('[data-testid="tool-login"]').exists()) await row.get('[data-testid="tool-toggle"]').trigger('click')
  await row.get('[data-testid="tool-login"]').trigger('click')
  await waitUntil(() => page.find(`[data-login="${tool}"]`).exists())
  await settle(2)
}

beforeEach(() => {
  LOGIN_TOOLS.forEach(forgetTool)
  observers = resizeObserverFake()
  viewportSize(1440, 900)
  fakeClock()
})

afterEach(() => {
  setDeviceView('mobile')
  pointerFake('mouse')
})

describe('on a wide screen', () => {
  it('opens each window right under the row of its tool, as high as its content', async () => {
    const w = await openScreen()
    await logIn(w, 'claude')
    await layOut('claude', 180)
    await logIn(w, 'codex')
    await layOut('codex', 190)
    expect(place('claude')).toEqual(['708px', '362px', '392px', '220px'])
    expect(place('codex')).toEqual(['708px', '420px', '392px', '230px'])
    await layOut('codex', 40)
    expect(place('codex')).toEqual(['708px', '420px', '392px', '80px'])
  })

  it('stays whole on the screen under a row near the bottom, and moves back when there is room', async () => {
    const w = await openScreen(800)
    await logIn(w, 'claude')
    await layOut('claude', 180)
    expect(place('claude')).toEqual(['708px', `${900 - 220 - 8}px`, '392px', '220px'])
    await layOut('claude', 40)
    expect(place('claude')).toEqual(['708px', '810px', '392px', '80px'])
    await resizeScreen(1000, 900)
    expect(place('claude')[0]).toBe(`${1000 - 392 - 8}px`)
  })

  it('stays where it was moved, keeps the size it was given, and starts under the row again', async () => {
    const w = await openScreen()
    await logIn(w, 'codex')
    await layOut('codex', 190)
    drag(part('codex', 'titlebar'), { x: 800, y: 430 }, { x: 600, y: 330 })
    await layOut('codex', 40)
    expect(place('codex')).toEqual(['508px', '320px', '392px', '80px'])
    drag(part('codex', 'resize-handle'), { x: 900, y: 400 }, { x: 950, y: 520 })
    await layOut('codex', 190)
    expect(place('codex')).toEqual(['508px', '320px', '442px', '200px'])
    await page.get('[data-modeless-action="close"]').trigger('click')
    await logIn(w, 'codex')
    await layOut('codex', 190)
    expect(place('codex')).toEqual(['708px', '420px', '392px', '230px'])
  })
})

describe('on a small screen', () => {
  const fills = (tool: Tool) => panel(tool).classList.contains('is-fullscreen')

  it('fills a 390 px screen with every window, and goes under the row when the screen gets wide', async () => {
    viewportSize(390, 844)
    const w = await openScreen()
    for (const tool of LOGIN_TOOLS) {
      await logIn(w, tool)
      await layOut(tool, 190)
      expect(fills(tool)).toBe(true)
      expect(place(tool)).toEqual(['', '', '', ''])
      expect(part(tool, 'resize-handle')).toBeNull()
    }
    await resizeScreen(1440, 900)
    expect(fills('codex')).toBe(false)
    expect(place('codex')).toEqual(['708px', '420px', '392px', '230px'])
  })

  it.each([[390, 844], [844, 390]])('fills the screen of a phone that shows the PC view at %i x %i', async (width, height) => {
    viewportSize(width, height)
    pointerFake('touch')
    setDeviceView('desktop')
    expect([useDevice().isPhone.value, useDevice().isTouchDevice.value]).toEqual([false, true])
    const w = await openScreen()
    await logIn(w, 'codex')
    expect(fills('codex')).toBe(true)
    expect(place('codex')).toEqual(['', '', '', ''])
  })
})
