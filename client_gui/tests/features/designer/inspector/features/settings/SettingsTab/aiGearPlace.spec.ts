import { DOMWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { viewportSize } from '@testkit/browser/viewportSize'
import { mountAiTab } from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'
import { settle } from '@testkit/time/settle'

const ADVANCED = '[data-test="inspector-ai-advanced"]'
const ROLES = ['instruction', 'execution', 'review']

// The browser window is 1024 x 768 and every role row is 300px wide and 32px high.
async function mountPlaced() {
  viewportSize(1024, 768)
  const sizes = resizeObserverFake()
  const mounted = await mountAiTab({ realTeleport: true })
  const { wrapper } = mounted
  /** Put every role row at `top` in the browser window. */
  const rowsAt = (top: number) => {
    for (const role of ROLES) elementSize(wrapper.get(`[data-gear="${role}"]`).element.closest('.inspector-ai-role-line')!, { top, height: 32, width: 300 })
  }
  /** Give the open window its content height and tell the size observer, as the browser does once it is drawn. */
  const popGrows = async (pop: { element: Element }, height: number) => {
    elementSize(pop.element, { width: 360, height, scrollHeight: height - 2 })
    sizes.resize(pop.element, { width: 360, height })
    await settle(2)
  }
  const openGear = async (role: string) => {
    await wrapper.get(`[data-gear="${role}"]`).trigger('click')
    await settle(2)
    return new DOMWrapper(document.body.querySelector<HTMLElement>(`${ADVANCED}[data-for="${role}"]`)!)
  }
  return { ...mounted, sizes, rowsAt, popGrows, openGear }
}

describe('SettingsTab gear window place', () => {
  it('opens under its row when it fits in the browser window, above it when only that fits, capped only when neither does, and follows a scroll', async () => {
    const { wrapper, rowsAt, popGrows, openGear } = await mountPlaced()
    // The row is at the bottom: 22px under it, 686px above it, so the whole window goes above, its right edge on the row's.
    rowsAt(700)
    let pop = await openGear('review')
    await popGrows(pop, 200)
    let style = pop.attributes('style') ?? ''
    // The window is drawn, and the old room-making wrapper is not (nothing makes room for the window inside the Inspector body).
    expect(pop.exists()).toBe(true)
    expect(wrapper.find('.inspector-ai-pop-room').exists()).toBe(false)
    expect(pop.attributes('data-place')).toBe('above')
    expect(pop.classes()).toContain('is-above')
    expect(style).toContain('bottom: 74px')
    expect(style).toContain('left: 8px')
    expect(style).toContain('width: 360px')
    expect(style).not.toContain('max-height')
    expect(style).not.toContain('hidden')

    // A row near the top: under it, whole.
    rowsAt(40)
    pop = await openGear('execution')
    await popGrows(pop, 200)
    style = pop.attributes('style') ?? ''
    expect(pop.attributes('data-place')).toBe('below')
    expect(pop.classes()).not.toContain('is-above')
    expect(style).toContain('top: 78px')
    expect(style).not.toContain('max-height')

    // The Inspector body scrolls: the window follows its gear.
    rowsAt(100)
    document.body.dispatchEvent(new Event('scroll'))
    await settle(2)
    expect(pop.attributes('style')).toContain('top: 138px')

    // Too high for either side of the browser window: the larger side (under, 422px) with the height capped there.
    await wrapper.get('[data-gear="execution"]').trigger('click')
    await settle(2)
    rowsAt(300)
    pop = await openGear('review')
    await popGrows(pop, 900)
    style = pop.attributes('style') ?? ''
    expect(pop.attributes('data-place')).toBe('below')
    expect(style).toContain('top: 338px')
    expect(style).toContain('max-height: 422px')
    await wrapper.get('[data-gear="review"]').trigger('click')
    await settle(2)
    expect(document.body.querySelector(ADVANCED)).toBeNull()
  })

  it('places the window again when its content grows and keeps it in the browser window when its row is scrolled out of sight', async () => {
    const { wrapper, sizes, rowsAt, popGrows, openGear } = await mountPlaced()
    // The row is at 400 to 432: 322px under it, 386px above it, so a 200px window goes under.
    rowsAt(400)
    const pop = await openGear('execution')
    await popGrows(pop, 200)
    expect(pop.attributes('data-place')).toBe('below')
    expect(pop.attributes('style')).toContain('top: 438px')
    expect(sizes.observed()).toContain(pop.element)

    // Nothing in it changed: a size note alone does not move it.
    sizes.resize(pop.element, { width: 360, height: 200 })
    await settle(2)
    expect(pop.attributes('style')).toContain('top: 438px')

    // A row is added inside (360px now): it no longer fits under, fits whole above, so it turns above, not cut and not capped.
    await popGrows(pop, 360)
    let style = pop.attributes('style') ?? ''
    expect(pop.attributes('data-place')).toBe('above')
    expect(style).toContain('bottom: 374px')
    expect(style).not.toContain('max-height')

    // The row is scrolled out of sight above (its bottom at -40px): the window waits at the top edge, not at -34px.
    elementSize(pop.element, { width: 360, height: 200, scrollHeight: 198 })
    rowsAt(-72)
    document.body.dispatchEvent(new Event('scroll'))
    await settle(2)
    style = pop.attributes('style') ?? ''
    expect(pop.attributes('data-place')).toBe('below')
    expect(style).toContain('top: 8px')
    expect(style).not.toContain('max-height')

    // ... and out of sight below: it waits at the bottom edge.
    rowsAt(800)
    document.body.dispatchEvent(new Event('scroll'))
    await settle(2)
    style = pop.attributes('style') ?? ''
    expect(pop.attributes('data-place')).toBe('above')
    expect(style).toContain('bottom: 8px')
    expect(style).not.toContain('max-height')

    await wrapper.get('[data-gear="execution"]').trigger('click')
    await settle(2)
    expect(sizes.observed()).toEqual([])
  })
})
