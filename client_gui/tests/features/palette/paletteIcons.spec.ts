import { describe, expect, it } from 'vitest'
import { DEFAULT_PALETTE_ICON, PALETTE_ICON_CHOICES, paletteIconPath } from '@/features/palette/paletteIcons'

describe('palette icons', () => {
  it('offers the 34 picker glyphs of the deck and falls back to document for unknown keys', () => {
    expect(PALETTE_ICON_CHOICES).toHaveLength(34)
    expect(new Set(PALETTE_ICON_CHOICES).size).toBe(34)
    for (const key of PALETTE_ICON_CHOICES) expect(paletteIconPath(key)).toMatch(/^M/)
    expect(paletteIconPath('nope')).toBe(paletteIconPath(DEFAULT_PALETTE_ICON))
    expect(paletteIconPath('constructor')).toBe(paletteIconPath(DEFAULT_PALETTE_ICON))
  })
})
