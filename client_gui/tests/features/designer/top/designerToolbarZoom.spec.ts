import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import DesignerToolbar from '@/features/designer/top/DesignerToolbar.vue'

const shownZoom = (select: { element: Element }) => (select.element as HTMLSelectElement).selectedOptions[0]?.text

describe('Toolbar zoom control', () => {
  it('shows the current zoom once, also one that is no preset, and offers the presets', async () => {
    const { wrapper: toolbar } = await mountApp(DesignerToolbar, { props: { runPhase: 'idle', density: 'normal', zoom: 115 } })
    const zoomParts = toolbar.findAll('[data-test^="designer-tool-zoom"]')
    expect(zoomParts).toHaveLength(1)
    expect(toolbar.findAll('output')).toHaveLength(0)
    const select = zoomParts[0]!
    expect(select.element.tagName).toBe('SELECT')
    expect(select.findAll('option').map((o) => o.text())).toEqual(['25%', '50%', '75%', '100%', '115%', '150%', '200%'])
    expect(shownZoom(select)).toBe('115%')
    expect((select.element as HTMLSelectElement).value).toBe('115')
    // Nothing else in the Toolbar shows a percent.
    const outside = toolbar.text().replace(select.text(), '')
    expect(outside).not.toMatch(/%/)

    await toolbar.setProps({ zoom: 75 })
    expect(select.findAll('option').map((o) => o.text())).toEqual(['25%', '50%', '75%', '100%', '150%', '200%'])
    expect(shownZoom(select)).toBe('75%')
  })

  it('emits the chosen percent and then shows the zoom the Canvas reports, not the bare choice', async () => {
    const { wrapper: toolbar } = await mountApp(DesignerToolbar, { props: { runPhase: 'idle', density: 'normal', zoom: 130 } })
    const select = toolbar.get('[data-test="designer-tool-zoom"]')
    await select.setValue('50')
    expect(toolbar.emitted('update:zoom')).toEqual([[50]])
    // The Canvas has not reported a new zoom: the control keeps showing the real one.
    await settle()
    expect(shownZoom(select)).toBe('130%')
    await toolbar.setProps({ zoom: 50 })
    expect(shownZoom(select)).toBe('50%')
  })

  it('is unavailable without a work target', async () => {
    const { wrapper: toolbar } = await mountApp(DesignerToolbar, {
      props: { runPhase: 'idle', density: 'normal', zoom: 100, disabled: true },
    })
    expect(toolbar.get('[data-test="designer-tool-zoom"]').attributes('disabled')).toBeDefined()
  })
})
