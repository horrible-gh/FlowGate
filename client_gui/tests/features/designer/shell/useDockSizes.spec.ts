import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { DESIGNER_CENTER_MIN_WIDTH } from '@/features/designer/shell/designerLayout'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { byTest } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  bottomHeight,
  dragHandle,
  leftWidth,
  mountSizedShell,
  resizeShellWindow,
  rightWidth,
  serveSizedShell,
} from '@testkit/seed/features/designer/shell/dockMeasure'

const SAVED = { designer_left_width: 420, designer_right_width: 510, designer_bottom_height: 240 }
const awaitingSizes = (wrapper: VueWrapper) => byTest(wrapper, 'designer-body').classes().includes('is-awaiting-sizes')

describe('saved Dock sizes', () => {
  it('opens with the saved sizes', async () => {
    const settings = serveSizedShell(SAVED)
    const { wrapper } = await mountSizedShell()
    expect([leftWidth(wrapper), rightWidth(wrapper), bottomHeight(wrapper)]).toEqual([420, 510, '240px'])
    expect(settings.saved()).toEqual([])
  })

  it('keeps the Body unseen until the saved sizes are read, so the defaults never flash', async () => {
    const settings = serveSizedShell(SAVED)
    const read = settings.holdReads()
    const { wrapper } = await mountSizedShell()
    expect(awaitingSizes(wrapper)).toBe(true)
    expect(byTest(wrapper, 'designer-top').exists()).toBe(true)
    read.release()
    await settle(3)
    expect(awaitingSizes(wrapper)).toBe(false)
    expect(leftWidth(wrapper)).toBe(420)
  })

  it('a failed read draws the defaults and shows the Body', async () => {
    serveSizedShell(null)
    const { wrapper } = await mountSizedShell()
    expect(awaitingSizes(wrapper)).toBe(false)
    expect([leftWidth(wrapper), rightWidth(wrapper), bottomHeight(wrapper)]).toEqual([280, 300, '320px'])
  })

  it('a read that takes too long stops hiding the Body', async () => {
    const clock = fakeClock()
    const read = serveSizedShell(SAVED).holdReads()
    const { wrapper } = await mountSizedShell(null)
    expect(awaitingSizes(wrapper)).toBe(true)
    await clock.advance(1500)
    await settle()
    expect(awaitingSizes(wrapper)).toBe(false)
    read.release()
    await settle(6)
  })

  it('saves once when the handle is let go, not while dragging', async () => {
    const settings = serveSizedShell()
    const { wrapper } = await mountSizedShell()
    await dragHandle(wrapper, 'designer-left-resize', 120, 0, false)
    expect(leftWidth(wrapper)).toBe(400)
    expect(settings.saved()).toEqual([])
    document.dispatchEvent(new MouseEvent('mouseup'))
    await settle(3)
    expect(settings.saved()).toEqual([{ designer_left_width: 400, designer_right_width: 300, designer_bottom_height: 320 }])

    await dragHandle(wrapper, 'designer-right-resize', -100, 0)
    await dragHandle(wrapper, 'designer-bottom-resize', 0, 80)
    expect(settings.saved().slice(1)).toEqual([
      { designer_left_width: 400, designer_right_width: 400, designer_bottom_height: 320 },
      { designer_left_width: 400, designer_right_width: 400, designer_bottom_height: 240 },
    ])
  })

  it('a let-go that changed nothing sends nothing', async () => {
    const settings = serveSizedShell()
    const { wrapper } = await mountSizedShell()
    await dragHandle(wrapper, 'designer-left-resize', 0, 0)
    expect(settings.saved()).toEqual([])
  })

  it('a failed save keeps the dragged size, shows nothing, and the next let-go saves again', async () => {
    const settings = serveSizedShell()
    const { wrapper } = await mountSizedShell()
    settings.refuseNextSave()
    await dragHandle(wrapper, 'designer-left-resize', 120, 0)
    expect(leftWidth(wrapper)).toBe(400)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(settings.saved()).toHaveLength(1)
    // Same size again: it is still sent, because the server never got it.
    await dragHandle(wrapper, 'designer-left-resize', 0, 0)
    expect(settings.saved()).toHaveLength(2)
    expect(settings.stored).toMatchObject({ designer_left_width: 400 })
  })

  it('a small window draws the Docks smaller without saving; a large one shows the chosen sizes again', async () => {
    const settings = serveSizedShell({ designer_left_width: 600, designer_right_width: 500, designer_bottom_height: 600 })
    const { wrapper, observers } = await mountSizedShell({ width: 1568, height: 800 })
    expect([leftWidth(wrapper), rightWidth(wrapper), bottomHeight(wrapper)]).toEqual([600, 500, '600px'])

    await resizeShellWindow(wrapper, observers, { width: 1100, height: 600 })
    expect(leftWidth(wrapper) + rightWidth(wrapper) + DESIGNER_CENTER_MIN_WIDTH).toBe(1100)
    expect(leftWidth(wrapper)).toBeLessThan(600)
    expect(rightWidth(wrapper)).toBeLessThan(500)
    expect(bottomHeight(wrapper)).toBe('440px')
    expect(settings.saved()).toEqual([])

    await resizeShellWindow(wrapper, observers, { width: 1568, height: 800 })
    expect([leftWidth(wrapper), rightWidth(wrapper), bottomHeight(wrapper)]).toEqual([600, 500, '600px'])
    expect(settings.saved()).toEqual([])
  })

  it('a drag in a small window starts from the size on screen', async () => {
    const settings = serveSizedShell({ designer_left_width: 600, designer_right_width: 500, designer_bottom_height: 320 })
    const { wrapper } = await mountSizedShell({ width: 1100, height: 900 })
    const shown = leftWidth(wrapper)
    await dragHandle(wrapper, 'designer-left-resize', -50, 0)
    expect(leftWidth(wrapper)).toBe(shown - 50)
    expect(settings.saved().at(-1)).toMatchObject({ designer_left_width: shown - 50, designer_right_width: 500 })
  })
})

async function chooseWindowReset(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('[data-test="designer-menu"][data-menu="window"]').trigger('click')
  await wrapper.get('[data-test="designer-menu-pop"][data-menu="window"] [data-command="window.reset-layout"]').trigger('click')
  await settle(3)
}

describe('Window menu reset of the layout', () => {
  it('goes back to the first sizes, both Docks shown and the project and Conversation tabs, and saves the sizes', async () => {
    const settings = serveSizedShell(SAVED)
    const { wrapper } = await mountSizedShell()
    await wrapper.get('[data-test="designer-menu"][data-menu="window"]').trigger('click')
    await wrapper.get('[data-test="designer-menu-pop"][data-menu="window"] [data-panel="left"]').trigger('click')
    await wrapper.get('[data-test="designer-menu"][data-menu="window"]').trigger('click')
    await wrapper.get('[data-test="designer-menu-pop"][data-menu="window"] [data-tab="git"]').trigger('click')
    expect(leftWidth(wrapper)).toBe(40)

    await chooseWindowReset(wrapper)
    expect([leftWidth(wrapper), rightWidth(wrapper), bottomHeight(wrapper)]).toEqual([280, 300, '320px'])
    expect(wrapper.find('[data-test="designer-left-resize"]').exists()).toBe(true)
    await wrapper.get('[data-test="designer-menu"][data-menu="window"]').trigger('click')
    const pop = wrapper.get('[data-test="designer-menu-pop"][data-menu="window"]')
    expect(pop.findAll('[data-test="designer-menu-tab"][aria-checked="true"]').map((element) => element.attributes('data-tab'))).toEqual(['project', 'conversation'])
    expect(pop.findAll('[data-test="designer-menu-panel"]').map((element) => element.attributes('aria-checked'))).toEqual(['true', 'true', 'true', 'true'])
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(settings.saved()).toEqual([{ designer_left_width: 280, designer_right_width: 300, designer_bottom_height: 320 }])
  })

  it('already at the first layout: nothing happens and nothing is sent', async () => {
    const settings = serveSizedShell()
    const { wrapper } = await mountSizedShell()
    await chooseWindowReset(wrapper)
    expect([leftWidth(wrapper), rightWidth(wrapper), bottomHeight(wrapper)]).toEqual([280, 300, '320px'])
    expect(settings.saved()).toEqual([])
  })
})
