import { describe, expect, it } from 'vitest'
import { DEFAULT_PALETTE_ITEMS, paletteItemDefinition, paletteNodeSpec } from '@/features/palette/paletteCatalog'

describe('paletteNodeSpec', () => {
  it('maps document cards, the confirm card and custom cards onto Graph node types', () => {
    const def = (id: string) => paletteItemDefinition(DEFAULT_PALETTE_ITEMS.find((i) => i.id === id)!, id)
    expect(paletteNodeSpec(def('task'))).toEqual({ nodeType: 'document', docType: 'T', paletteItemId: 'task', label: 'task', kind: 'task' })
    expect(paletteNodeSpec(def('confirm'))).toMatchObject({ nodeType: 'gate', docType: null, kind: 'approval' })
    expect(paletteNodeSpec({ ...def('task'), itemId: 'custom.1', custom: true, docType: null, nodeKind: 'custom.1' }).nodeType).toBe('custom')
  })
})
