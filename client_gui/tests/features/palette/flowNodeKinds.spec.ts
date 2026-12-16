import { describe, expect, it } from 'vitest'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { DESIGN_DOC_TYPE_ICONS, DESIGN_DOC_TYPE_LABELS, flowNodeKindDisplay, flowNodeKindLabelKey } from '@/features/palette/flowNodeKinds'
import { DEFAULT_PALETTE_ITEMS } from '@/features/palette/paletteCatalog'
import { paletteIconPath } from '@/features/palette/paletteIcons'
import { mixedGraph } from '@testkit/seed/features/designer/center/canvasGraphs'

describe('design card display', () => {
  it('gives every design Palette card the design purple, while other categories keep their own colours', () => {
    const accent = flowNodeKindDisplay('design').accent
    expect(accent).toBe('#9b72ff')
    const design = DEFAULT_PALETTE_ITEMS.filter((item) => item.category === 'design')
    expect(design.map((item) => [item.id, item.accent])).toEqual([
      ['basic_design', accent], ['protocol', accent], ['logic', accent], ['db_design', accent],
    ])
    expect(DEFAULT_PALETTE_ITEMS.find((item) => item.id === 'task')?.accent).toBe('#f59e0b')
  })

  it('names a design card after its Palette card, by document type', () => {
    for (const item of DEFAULT_PALETTE_ITEMS.filter((i) => i.category === 'design')) {
      expect(DESIGN_DOC_TYPE_LABELS[item.docType!]).toBe(item.labelKey)
      expect(flowNodeKindLabelKey('design', item.docType)).toBe(`gui.designer.palette.items.${item.labelKey}`)
    }
    expect(flowNodeKindLabelKey('design', 'db')).toBe('gui.designer.palette.items.db_design')
    expect(flowNodeKindLabelKey('design', 'DS')).toBe('gui.designer.center.node_kinds.design')
    expect(flowNodeKindLabelKey('design', null)).toBe('gui.designer.center.node_kinds.design')
    expect(flowNodeKindLabelKey('task', 'T')).toBe('gui.designer.center.node_kinds.task')
    expect(flowNodeKindLabelKey('custom.7', null)).toBe('gui.designer.center.node_kinds.unknown')
    expect(toVueFlowNodes(mixedGraph(), null).map((n) => n.data.docType ?? null)).toEqual([null, null, 'L', 'DB'])
  })

  it('draws each design document type with its own glyph, the one its Palette card shows', () => {
    const design = DEFAULT_PALETTE_ITEMS.filter((i) => i.category === 'design')
    const icons = design.map((item) => flowNodeKindDisplay('design', item.docType).icon)
    expect(new Set(icons).size).toBe(4)
    for (const item of design) {
      expect(flowNodeKindDisplay('design', item.docType).icon, item.id).toBe(paletteIconPath(item.icon))
      expect(DESIGN_DOC_TYPE_ICONS[item.docType!]).toBe(paletteIconPath(item.icon))
      expect(flowNodeKindDisplay('design', item.docType).accent).toBe('#9b72ff')
    }
    expect(flowNodeKindDisplay('design', 'db').icon).toBe(DESIGN_DOC_TYPE_ICONS.DB)
    // DS and no type keep the generic design glyph; other kinds ignore the document type.
    const generic = flowNodeKindDisplay('design').icon
    expect(flowNodeKindDisplay('design', 'DS').icon).toBe(generic)
    expect(flowNodeKindDisplay('task', 'L').icon).toBe(flowNodeKindDisplay('task').icon)
    expect(flowNodeKindDisplay('design', 'constructor').icon).toBe(generic)
  })
})
