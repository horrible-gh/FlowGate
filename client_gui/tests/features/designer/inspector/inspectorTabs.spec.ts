import { describe, expect, it } from 'vitest'
import {
  DEFAULT_INSPECTOR_TAB,
  INSPECTOR_TAB_GAP,
  INSPECTOR_TAB_MIN_WIDTH,
  INSPECTOR_TAB_STRIP_PADDING_X,
  INSPECTOR_TABS,
  inspectorTabStripMinWidth,
  inspectorTabsWith,
  resolveInspectorTab,
} from '@/features/designer/inspector/inspectorTabs'
import {
  DESIGNER_BOTTOM_INSPECTOR_MIN_WIDTH,
  DESIGNER_BOTTOM_MINIMAP_MIN_WIDTH,
  DESIGNER_CENTER_MIN_WIDTH,
} from '@/features/designer/shell/designerLayout'

describe('inspector tab rules', () => {
  it('lists the tabs in a fixed order whatever order the contributions come in', () => {
    expect(INSPECTOR_TABS).toEqual(['documents', 'settings', 'ai', 'qna'])
    expect(inspectorTabsWith(['settings', 'documents', 'qna'])).toEqual(['documents', 'settings', 'qna'])
    expect(inspectorTabsWith(['ai', 'settings', 'qna', 'documents'])).toEqual(['documents', 'settings', 'ai', 'qna'])
    expect(inspectorTabsWith(['qna', 'documents'])).toEqual(['documents', 'qna'])
    expect(inspectorTabsWith(['documents', 'documents', 'unknown'])).toEqual(['documents'])
    expect(inspectorTabsWith([])).toEqual([])
    expect(DEFAULT_INSPECTOR_TAB).toBe('documents')
  })

  it('keeps an available tab and falls back to the first shown tab otherwise', () => {
    expect(resolveInspectorTab('qna', inspectorTabsWith(['documents', 'qna']))).toBe('qna')
    expect(resolveInspectorTab('settings', INSPECTOR_TABS)).toBe('settings')
    expect(resolveInspectorTab('settings', inspectorTabsWith(['documents', 'qna']))).toBe('documents')
    expect(resolveInspectorTab('settings', inspectorTabsWith(['qna']))).toBe('qna')
    // No tab shown (a Node without a document): the selection is left for the next Node.
    expect(resolveInspectorTab('settings', [])).toBe('settings')
  })
})

// jsdom has no layout engine, so the narrow-width rules are checked on the numbers the Dock grid and the tab strip are built from.

/** Width of each bottom Dock track for a Center width, as CSS grid resolves `minmax(min, n fr)`. */
function bottomDockTracks(centerWidth: number) {
  const inspectorMin = DESIGNER_BOTTOM_INSPECTOR_MIN_WIDTH
  const minimapMin = DESIGNER_BOTTOM_MINIMAP_MIN_WIDTH
  let inspector = (centerWidth * 7) / 10
  let minimap = (centerWidth * 3) / 10
  if (inspector < inspectorMin) [inspector, minimap] = [inspectorMin, centerWidth - inspectorMin]
  if (minimap < minimapMin) [inspector, minimap] = [centerWidth - minimapMin, minimapMin]
  return { inspector, minimap }
}

describe('inspector at the Center minimum width', () => {
  it.each([DESIGNER_CENTER_MIN_WIDTH, 400, 480, 900])('a %ipx Center leaves the Inspector room for every tab', (center) => {
    const { inspector, minimap } = bottomDockTracks(center)
    expect(inspector + minimap).toBeCloseTo(center)
    expect(minimap).toBeGreaterThanOrEqual(DESIGNER_BOTTOM_MINIMAP_MIN_WIDTH)
    expect(inspector).toBeGreaterThanOrEqual(inspectorTabStripMinWidth(INSPECTOR_TABS.length))
  })

  it('keeps a two-letter Korean label inside the minimum tab width', () => {
    // 2 Hangul glyphs at 12px + 12px padding on each side.
    expect(INSPECTOR_TAB_MIN_WIDTH).toBeGreaterThanOrEqual(2 * 12 + 2 * 12)
    expect(inspectorTabStripMinWidth(4)).toBe(4 * INSPECTOR_TAB_MIN_WIDTH + 3 * INSPECTOR_TAB_GAP + 2 * INSPECTOR_TAB_STRIP_PADDING_X)
    expect(inspectorTabStripMinWidth(0)).toBe(2 * INSPECTOR_TAB_STRIP_PADDING_X)
  })
})
