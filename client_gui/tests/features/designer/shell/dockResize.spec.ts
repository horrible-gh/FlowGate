import { describe, expect, it } from 'vitest'
import {
  DESIGNER_BOTTOM_MIN_HEIGHT,
  DESIGNER_CENTER_MIN_WIDTH,
  DESIGNER_LEFT_MIN_WIDTH,
  DESIGNER_RIGHT_MIN_WIDTH,
  DESIGNER_WORKSPACE_MIN_HEIGHT,
} from '@/features/designer/shell/designerLayout'
import { settle } from '@testkit/time/settle'
import { activateCanvas, byTest, tabNames } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  bodyColumns,
  bottomHeight,
  dragHandle,
  leftWidth,
  mountSizedShell,
  rightWidth,
  serveSizedShell,
} from '@testkit/seed/features/designer/shell/dockMeasure'

describe('Dock resize handles', () => {
  it('puts a handle on each Dock ↔ Center line', async () => {
    serveSizedShell()
    const { wrapper } = await mountSizedShell()
    for (const [test, orientation] of [
      ['designer-left-resize', 'vertical'],
      ['designer-right-resize', 'vertical'],
      ['designer-bottom-resize', 'horizontal'],
    ] as const) {
      expect(byTest(wrapper, test).attributes('role'), test).toBe('separator')
      expect(byTest(wrapper, test).attributes('aria-orientation'), test).toBe(orientation)
    }
    expect(byTest(wrapper, 'designer-left-resize').element.nextElementSibling?.getAttribute('data-test')).toBe('designer-center-column')
    expect(byTest(wrapper, 'designer-right-resize').element.nextElementSibling?.getAttribute('data-test')).toBe('designer-right-dock')
    expect(byTest(wrapper, 'designer-bottom-resize').element.nextElementSibling?.getAttribute('data-test')).toBe('designer-bottom-dock')
  })

  it('dragging the left line resizes the left Dock; the Center takes the rest', async () => {
    serveSizedShell()
    const { wrapper } = await mountSizedShell()
    await dragHandle(wrapper, 'designer-left-resize', 120, 0)
    expect(leftWidth(wrapper)).toBe(400)
    expect(bodyColumns(wrapper)).toBe(`400px minmax(${DESIGNER_CENTER_MIN_WIDTH}px, 1fr) 300px`)
    await dragHandle(wrapper, 'designer-left-resize', -150, 0)
    expect(leftWidth(wrapper)).toBe(250)
    expect(rightWidth(wrapper)).toBe(300)
  })

  it('dragging the right line toward the Center widens the right Dock', async () => {
    serveSizedShell()
    const { wrapper } = await mountSizedShell()
    await dragHandle(wrapper, 'designer-right-resize', -100, 0)
    expect(rightWidth(wrapper)).toBe(400)
    expect(bodyColumns(wrapper)).toBe(`280px minmax(${DESIGNER_CENTER_MIN_WIDTH}px, 1fr) 400px`)
    await dragHandle(wrapper, 'designer-right-resize', 60, 0)
    expect(rightWidth(wrapper)).toBe(340)
    expect(leftWidth(wrapper)).toBe(280)
  })

  it('dragging the bottom line up raises the bottom Dock; the Workspace takes the rest', async () => {
    serveSizedShell()
    const { wrapper } = await mountSizedShell()
    await dragHandle(wrapper, 'designer-bottom-resize', 0, -100)
    // The bottom Dock starts at 320px.
    expect(bottomHeight(wrapper)).toBe('420px')
    await dragHandle(wrapper, 'designer-bottom-resize', 0, 180)
    expect(bottomHeight(wrapper)).toBe('240px')
  })

  it('follows the pointer while dragging and stops after mouseup', async () => {
    serveSizedShell()
    const { wrapper } = await mountSizedShell()
    const handle = byTest(wrapper, 'designer-left-resize').element
    handle.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, button: 0, clientX: 280 }))
    document.dispatchEvent(new MouseEvent('mousemove', { clientX: 300 }))
    await settle()
    expect(leftWidth(wrapper)).toBe(300)
    document.dispatchEvent(new MouseEvent('mousemove', { clientX: 330 }))
    await settle()
    expect(leftWidth(wrapper)).toBe(330)
    document.dispatchEvent(new MouseEvent('mouseup'))
    document.dispatchEvent(new MouseEvent('mousemove', { clientX: 500 }))
    await settle()
    expect(leftWidth(wrapper)).toBe(330)
  })

  it('only the primary button drags', async () => {
    serveSizedShell()
    const { wrapper } = await mountSizedShell()
    byTest(wrapper, 'designer-left-resize').element.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, button: 2, clientX: 280 }))
    document.dispatchEvent(new MouseEvent('mousemove', { clientX: 400 }))
    document.dispatchEvent(new MouseEvent('mouseup'))
    await settle()
    expect(leftWidth(wrapper)).toBe(280)
  })

  it('stops at each minimum and keeps the Center / Workspace minimum', async () => {
    serveSizedShell()
    const { wrapper } = await mountSizedShell()
    await dragHandle(wrapper, 'designer-left-resize', -1000, 0)
    expect(leftWidth(wrapper)).toBe(DESIGNER_LEFT_MIN_WIDTH)
    await dragHandle(wrapper, 'designer-right-resize', 1000, 0)
    expect(rightWidth(wrapper)).toBe(DESIGNER_RIGHT_MIN_WIDTH)
    await dragHandle(wrapper, 'designer-bottom-resize', 0, 1000)
    expect(bottomHeight(wrapper)).toBe(`${DESIGNER_BOTTOM_MIN_HEIGHT}px`)

    await dragHandle(wrapper, 'designer-left-resize', 3000, 0)
    expect(leftWidth(wrapper)).toBe(1600 - DESIGNER_RIGHT_MIN_WIDTH - DESIGNER_CENTER_MIN_WIDTH)
    // The left Dock already took the room; the right Dock cannot grow past its size.
    await dragHandle(wrapper, 'designer-right-resize', -3000, 0)
    expect(rightWidth(wrapper)).toBe(DESIGNER_RIGHT_MIN_WIDTH)
    await dragHandle(wrapper, 'designer-bottom-resize', 0, -3000)
    expect(bottomHeight(wrapper)).toBe(`${900 - DESIGNER_WORKSPACE_MIN_HEIGHT}px`)
  })

  it('a collapsed Dock has no handle and expands back to its dragged width', async () => {
    serveSizedShell()
    const { wrapper } = await mountSizedShell()
    await activateCanvas(wrapper)
    await dragHandle(wrapper, 'designer-left-resize', 70, 0)
    expect(leftWidth(wrapper)).toBe(350)

    await byTest(wrapper, 'designer-left-collapse').trigger('click')
    expect(leftWidth(wrapper)).toBe(40)
    expect(wrapper.find('[data-test="designer-left-resize"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-right-resize"]').exists()).toBe(true)

    await byTest(wrapper, 'designer-left-expand').trigger('click')
    expect(leftWidth(wrapper)).toBe(350)
    expect(wrapper.find('[data-test="designer-left-resize"]').exists()).toBe(true)
  })

  it('keeps the Docks, their parts and the open Flow in place while resizing', async () => {
    serveSizedShell()
    const { wrapper } = await mountSizedShell()
    await activateCanvas(wrapper)
    await dragHandle(wrapper, 'designer-left-resize', 50, 0)
    await dragHandle(wrapper, 'designer-right-resize', -50, 0)
    await dragHandle(wrapper, 'designer-bottom-resize', 0, -50)
    expect(wrapper.find('[data-test="project-explorer"]').exists()).toBe(true)
    expect(tabNames(wrapper)).toEqual(['F2Canvas'])
    // The Conversation is the tab shown first; the Palette tab is there and its part is made when the tab is first shown.
    expect(byTest(wrapper, 'designer-right-dock').find('[data-test="designer-right-pane-conversation"]').exists()).toBe(true)
    expect(byTest(wrapper, 'designer-right-dock').find('[data-tab="palette"]').exists()).toBe(true)
    expect(byTest(wrapper, 'designer-bottom-dock').find('[data-test="designer-inspector"]').exists()).toBe(true)
    expect(byTest(wrapper, 'designer-right-dock').find('[data-test="designer-right-tool-tabs"]').exists()).toBe(true)
    expect(leftWidth(wrapper)).toBe(330)
    expect(rightWidth(wrapper)).toBe(350)
    expect(bottomHeight(wrapper)).toBe('370px')
  })
})
