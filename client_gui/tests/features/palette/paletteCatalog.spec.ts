import { describe, expect, it } from 'vitest'
import { FLOW_NODE_KINDS } from '@/features/palette/flowNodeKinds'
import {
  DEFAULT_PALETTE_COLOR,
  DEFAULT_PALETTE_ITEMS,
  PALETTE_CATEGORIES,
  PALETTE_DRAG_MIME,
  createCustomPaletteItem,
  groupPaletteItems,
  paletteItemDefinition,
  readPaletteDragData,
  writePaletteDragData,
  type CustomPaletteItem,
} from '@/features/palette/paletteCatalog'
import { DEFAULT_PALETTE_ICON, paletteIconPath } from '@/features/palette/paletteIcons'
import { dragTransfer } from '@testkit/seed/features/palette/dragTransfer'

const custom = (n: number, category: CustomPaletteItem['category'] = 'design'): CustomPaletteItem => ({
  id: `custom.${n}`,
  category,
  nodeKind: `custom.${n}`,
  docType: null,
  icon: 'document',
  accent: DEFAULT_PALETTE_COLOR,
  custom: true,
  label: `c${n}`,
})

describe('default palette items', () => {
  it('lists the deck items per category in order', () => {
    expect(groupPaletteItems(DEFAULT_PALETTE_ITEMS).map((s) => [s.category, s.items.map((i) => i.id)])).toEqual([
      ['design', ['basic_design', 'protocol', 'logic', 'db_design']],
      ['workflow', ['research', 'task', 'test']],
      ['control', ['confirm', 'exec']],
    ])
  })

  it('reuses the known node kinds of the canvas and the document type codes', () => {
    for (const item of DEFAULT_PALETTE_ITEMS) {
      expect(FLOW_NODE_KINDS as readonly string[]).toContain(item.nodeKind)
      expect(item.custom).toBe(false)
    }
    expect(DEFAULT_PALETTE_ITEMS.map((i) => [i.id, i.nodeKind, i.docType])).toEqual([
      ['basic_design', 'design', 'D'],
      ['protocol', 'design', 'P'],
      ['logic', 'design', 'L'],
      ['db_design', 'design', 'DB'],
      ['research', 'research', 'N'],
      ['task', 'task', 'T'],
      ['test', 'test', 'TS'],
      ['confirm', 'approval', null],
      ['exec', 'exec', null],
    ])
  })

  it('has unique ids and a drawable icon and accent on every item', () => {
    const ids = DEFAULT_PALETTE_ITEMS.map((i) => i.id)
    expect(new Set(ids).size).toBe(ids.length)
    for (const item of DEFAULT_PALETTE_ITEMS) {
      expect(paletteIconPath(item.icon)).not.toBe(paletteIconPath('__none__'))
      expect(item.accent).toMatch(/^#[0-9a-f]{6}$/)
    }
  })

  it('keeps an empty category as a section', () => {
    expect(groupPaletteItems([]).map((s) => [s.category, s.items.length])).toEqual(PALETTE_CATEGORIES.map((c) => [c, 0]))
  })
})

describe('createCustomPaletteItem', () => {
  it('builds an item in the chosen category with a trimmed name', () => {
    const result = createCustomPaletteItem({ category: 'workflow', name: '  API 설계 ', icon: 'api', color: '#ec4899' }, DEFAULT_PALETTE_ITEMS)
    expect(result).toEqual({
      ok: true,
      item: {
        id: 'custom.1',
        category: 'workflow',
        nodeKind: 'custom.1',
        docType: null,
        icon: 'api',
        accent: '#ec4899',
        custom: true,
        label: 'API 설계',
      },
    })
  })

  it('refuses an empty or blank name and an unknown category', () => {
    expect(createCustomPaletteItem({ category: 'design', name: '   ', icon: 'api', color: '#ec4899' }, [])).toEqual({
      ok: false,
      error: 'name_required',
    })
    expect(createCustomPaletteItem({ category: 'git', name: 'x', icon: 'api', color: '#ec4899' }, [])).toEqual({
      ok: false,
      error: 'invalid_category',
    })
  })

  it('falls back to the default icon and color outside the dialog choices', () => {
    const result = createCustomPaletteItem({ category: 'control', name: 'x', icon: 'monitor', color: 'red' }, [])
    expect(result.ok && [result.item.icon, result.item.accent]).toEqual([DEFAULT_PALETTE_ICON, DEFAULT_PALETTE_COLOR])
  })

  it('takes the id above the highest custom id already taken', () => {
    const result = createCustomPaletteItem({ category: 'design', name: 'x', icon: 'api', color: DEFAULT_PALETTE_COLOR }, [
      ...DEFAULT_PALETTE_ITEMS,
      custom(1),
      custom(4),
    ])
    expect(result.ok && result.item.id).toBe('custom.5')
  })
})

describe('palette drag payload', () => {
  it('round-trips the item definition through a DataTransfer', () => {
    const definition = paletteItemDefinition(DEFAULT_PALETTE_ITEMS[1]!, '프로토콜')
    const transfer = dragTransfer()
    writePaletteDragData(transfer as unknown as DataTransfer, definition)
    expect(transfer.effectAllowed).toBe('copy')
    expect(transfer.getData('text/plain')).toBe('프로토콜')
    expect(readPaletteDragData(transfer)).toEqual({
      itemId: 'protocol',
      category: 'design',
      nodeKind: 'design',
      docType: 'P',
      label: '프로토콜',
      icon: 'flow',
      // Every design card shares the one purple of the design kind.
      accent: '#9b72ff',
      custom: false,
    })
  })

  it('returns null for a drag that does not carry a valid palette definition', () => {
    const transfer = dragTransfer()
    expect(readPaletteDragData(null)).toBeNull()
    expect(readPaletteDragData(transfer)).toBeNull()
    transfer.setData(PALETTE_DRAG_MIME, '{not json')
    expect(readPaletteDragData(transfer)).toBeNull()
    transfer.setData(PALETTE_DRAG_MIME, JSON.stringify({ itemId: 'x', nodeKind: 'task', label: 'x', category: 'git' }))
    expect(readPaletteDragData(transfer)).toBeNull()
  })
})
