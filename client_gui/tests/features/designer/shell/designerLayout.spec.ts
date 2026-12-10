import { describe, expect, it } from 'vitest'
import {
  DESIGNER_BOTTOM_MIN_HEIGHT,
  DESIGNER_CENTER_MIN_WIDTH,
  DESIGNER_LEFT_MIN_WIDTH,
  DESIGNER_RIGHT_MIN_WIDTH,
  DESIGNER_RIGHT_TOOLS,
  DESIGNER_WORKSPACE_MIN_HEIGHT,
  clampBottomHeight,
  clampDockSize,
  clampLeftWidth,
  clampRightWidth,
  createDesignerLayout,
  dockSizesFromStored,
  fitBottomHeight,
  fitDockWidths,
  normalizeDockSize,
  rightColumnWidth,
} from '@/features/designer/shell/designerLayout'

describe('drawing chosen sizes in a small window', () => {
  it('draws the chosen widths as they are while they fit', () => {
    expect(fitDockWidths(400, 500, true, true, 1568)).toEqual({ left: 400, right: 500 })
    expect(fitDockWidths(400, 500, true, true, 400 + 500 + DESIGNER_CENTER_MIN_WIDTH)).toEqual({ left: 400, right: 500 })
  })

  it('an unmeasured Body changes nothing', () => {
    expect(fitDockWidths(900, 900, true, true, 0)).toEqual({ left: 900, right: 900 })
    expect(fitBottomHeight(900, 0)).toBe(900)
  })

  it('too narrow: both Docks give way in proportion and the Center keeps its minimum', () => {
    const shown = fitDockWidths(600, 500, true, true, 1100)
    expect(shown.left + shown.right + DESIGNER_CENTER_MIN_WIDTH).toBe(1100)
    expect(shown.left).toBeLessThan(600)
    expect(shown.right).toBeLessThan(500)
    expect(shown.left).toBeGreaterThanOrEqual(200)
    expect(shown.right).toBeGreaterThanOrEqual(240)
  })

  it('never goes below a Dock minimum; narrower than that the Body scrolls as before', () => {
    expect(fitDockWidths(600, 500, true, true, 700)).toEqual({ left: 200, right: 240 })
  })

  it('a collapsed Dock (its rail) is left alone', () => {
    expect(fitDockWidths(40, 900, false, true, 1100)).toEqual({ left: 40, right: 700 })
    expect(fitDockWidths(900, 40, true, false, 1100)).toEqual({ left: 700, right: 40 })
  })

  it('the Dock dragged last keeps its width; the other gives way first', () => {
    expect(fitDockWidths(400, 500, true, true, 1100, 'left')).toEqual({ left: 400, right: 340 })
    expect(fitDockWidths(400, 500, true, true, 1100, 'right')).toEqual({ left: 240, right: 500 })
    // The other is already at its minimum: the kept one gives the rest.
    expect(fitDockWidths(700, 500, true, true, 1100, 'left')).toEqual({ left: 500, right: 240 })
  })

  it('the Bottom Dock leaves the Workspace its minimum and keeps its own', () => {
    expect(fitBottomHeight(320, 900)).toBe(320)
    expect(fitBottomHeight(600, 600)).toBe(440)
    expect(fitBottomHeight(600, 250)).toBe(160)
  })

  it('a missing or strange saved size reads as its default', () => {
    expect(dockSizesFromStored({ leftWidth: 420, rightWidth: 510, bottomHeight: 240 })).toEqual({ leftWidth: 420, rightWidth: 510, bottomHeight: 240 })
    expect(dockSizesFromStored({ leftWidth: undefined, rightWidth: '510', bottomHeight: 5 })).toEqual({ leftWidth: 280, rightWidth: 300, bottomHeight: 320 })
    for (const bad of [null, '420', 199, 4001, 300.5, true, Number.NaN]) {
      expect(normalizeDockSize('leftWidth', bad), String(bad)).toBe(280)
    }
    expect(normalizeDockSize('bottomHeight', 160)).toBe(160)
  })
})

describe('resize bounds', () => {
  it('keeps a size within its minimum and the room the Center leaves', () => {
    expect(clampDockSize(100, 200, 500, 280)).toBe(200)
    expect(clampDockSize(350.4, 200, 500, 280)).toBe(350)
    expect(clampDockSize(900, 200, 500, 280)).toBe(500)
  })

  it('without room a Dock may shrink but not grow past its current size', () => {
    expect(clampDockSize(400, 200, 100, 280)).toBe(280)
    expect(clampDockSize(240, 200, 100, 280)).toBe(240)
  })

  it('leaves the Center its minimum width beside the other Dock', () => {
    const layout = createDesignerLayout()
    expect(clampLeftWidth(layout, 2000, 1600)).toBe(1600 - 300 - DESIGNER_CENTER_MIN_WIDTH)
    expect(clampRightWidth(layout, 2000, 1600)).toBe(1600 - 280 - DESIGNER_CENTER_MIN_WIDTH)
    expect(clampLeftWidth(layout, 10, 1600)).toBe(DESIGNER_LEFT_MIN_WIDTH)
    expect(clampRightWidth(layout, 10, 1600)).toBe(DESIGNER_RIGHT_MIN_WIDTH)
    // A collapsed Dock counts as its rail.
    expect(clampLeftWidth({ ...layout, rightCollapsed: true }, 2000, 1600)).toBe(1600 - 40 - DESIGNER_CENTER_MIN_WIDTH)
  })

  it('leaves the Workspace its minimum height above the bottom Dock', () => {
    const layout = createDesignerLayout()
    expect(clampBottomHeight(layout, 2000, 900)).toBe(900 - DESIGNER_WORKSPACE_MIN_HEIGHT)
    expect(clampBottomHeight(layout, 10, 900)).toBe(DESIGNER_BOTTOM_MIN_HEIGHT)
  })
})

describe('right tool panel state', () => {
  it('starts on the Conversation and keeps the 300px right column', () => {
    const layout = createDesignerLayout()
    expect(DESIGNER_RIGHT_TOOLS).toEqual(['conversation', 'palette', 'git'])
    expect(layout.activeRightTool).toBe('conversation')
    expect(rightColumnWidth(layout)).toBe(300)
  })
})
