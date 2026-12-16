import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { setCanvasZoom } from '@testkit/seed/features/designer/shell/canvasViewport'
import { activateCanvas, byTest, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { openMenu } from '@testkit/seed/features/designer/top/topBandScreen'
import { settle } from '@testkit/time/settle'

const CANVAS_FLOW = 'p.ui.0002'

beforeEach(() => {
  prepareShell()
  // The viewport controls persist the Canvas layout as well as updating the live zoom.
  apiFake.on(`PUT /api/v1/flows/${CANVAS_FLOW}/canvas/layout`, (request) => {
    const body = request.body as { positions?: unknown[]; viewport?: unknown }
    return apiFake.ok({ ok: true, saved_positions: body.positions?.length ?? 0, viewport_saved: !!body.viewport, ignored: [] })
  })
})

const tool = (wrapper: VueWrapper, command: string) => wrapper.get(`[data-test="designer-tool"][data-command="${command}"]`)
// The one zoom control shows the zoom as its chosen entry.
const toolbarZoom = (wrapper: VueWrapper) => (byTest(wrapper, 'designer-tool-zoom').element as HTMLSelectElement).selectedOptions[0]?.text
const canvasZoom = (wrapper: VueWrapper) => Number(byTest(wrapper, 'designer-canvas').attributes('data-zoom'))

async function menuCommand(wrapper: VueWrapper, command: string) {
  const menu = await openMenu(wrapper, 'view')
  await menu.get(`[data-test="designer-menu-item"][data-command="${command}"]`).trigger('click')
  await settle(6)
}

// The Toolbar and the View menu drive the same Canvas viewport (fit, zoom in / out, 100%, zoom select) and the Toolbar value follows it.
describe('Designer Shell: Canvas view controls', () => {
  it('Toolbar and View menu zoom the same Canvas and the Toolbar value follows', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    await setCanvasZoom(CANVAS_FLOW, 1)
    expect(toolbarZoom(wrapper)).toBe('100%')

    await tool(wrapper, 'view.zoom-in').trigger('click')
    await settle(6)
    const zoomedIn = canvasZoom(wrapper)
    expect(zoomedIn).toBeGreaterThan(1)
    expect(toolbarZoom(wrapper)).toBe(`${Math.round(zoomedIn * 100)}%`)

    await menuCommand(wrapper, 'view.zoom-out')
    expect(canvasZoom(wrapper)).toBeCloseTo(1, 5)
    expect(toolbarZoom(wrapper)).toBe('100%')

    await tool(wrapper, 'view.zoom-out').trigger('click')
    await settle(6)
    expect(canvasZoom(wrapper)).toBeLessThan(1)
    await menuCommand(wrapper, 'view.zoom-reset')
    expect(canvasZoom(wrapper)).toBe(1)
    expect(toolbarZoom(wrapper)).toBe('100%')
  })

  it('the Toolbar zoom select sets the Canvas zoom', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    await byTest(wrapper, 'designer-tool-zoom').setValue('50')
    await settle(6)
    expect(canvasZoom(wrapper)).toBe(0.5)
    expect(toolbarZoom(wrapper)).toBe('50%')
    expect((byTest(wrapper, 'designer-tool-zoom').element as HTMLSelectElement).value).toBe('50')
  })

  // 115% (no preset) is shown once and stays one with zoom in / out, presets and 100%.
  it('a zoom that is no preset (115%) is shown once and follows zoom in / out, a preset and 100%', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    await setCanvasZoom(CANVAS_FLOW, 1.15)
    expect(wrapper.findAll('[data-test^="designer-tool-zoom"]')).toHaveLength(1)
    expect(byTest(wrapper, 'designer-toolbar').findAll('output')).toHaveLength(0)
    expect(toolbarZoom(wrapper)).toBe('115%')
    const options = () => byTest(wrapper, 'designer-tool-zoom').findAll('option').map((option) => option.text())
    expect(options().filter((text) => text === '115%')).toHaveLength(1)

    await tool(wrapper, 'view.zoom-in').trigger('click')
    await settle(6)
    expect(toolbarZoom(wrapper)).toBe(`${Math.round(canvasZoom(wrapper) * 100)}%`)
    expect(canvasZoom(wrapper)).toBeGreaterThan(1.15)
    expect(options()).not.toContain('115%')

    await menuCommand(wrapper, 'view.zoom-out')
    expect(canvasZoom(wrapper)).toBeCloseTo(1.15, 5)
    expect(toolbarZoom(wrapper)).toBe('115%')

    await byTest(wrapper, 'designer-tool-zoom').setValue('75')
    await settle(6)
    expect(canvasZoom(wrapper)).toBe(0.75)
    expect(toolbarZoom(wrapper)).toBe('75%')

    await menuCommand(wrapper, 'view.zoom-reset')
    expect(canvasZoom(wrapper)).toBe(1)
    expect(toolbarZoom(wrapper)).toBe('100%')
  })

  it('fit from the Toolbar and from the menu keeps the zoom inside the range', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    await byTest(wrapper, 'designer-tool-zoom').setValue('200')
    await settle(6)
    await tool(wrapper, 'view.fit').trigger('click')
    await settle(6)
    expect(canvasZoom(wrapper)).toBeGreaterThanOrEqual(0.25)
    expect(canvasZoom(wrapper)).toBeLessThanOrEqual(2)
    await menuCommand(wrapper, 'view.fit')
    expect(canvasZoom(wrapper)).toBeGreaterThanOrEqual(0.25)
  })
})
