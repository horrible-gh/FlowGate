import { onTestFinished, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import {
  DEFAULT_PALETTE_ITEMS,
  paletteItemDefinition,
  paletteNodeSpec,
  placedPaletteDefinition,
} from '@/features/palette/paletteCatalog'

registerAppMessages(i18n)

// A default Palette card is labelled in the language of the placing moment; a custom one keeps its own words.

type Locale = 'ko' | 'ja' | 'en'

function speak(locale: Locale): void {
  i18n.global.locale.value = locale
  onTestFinished(() => { i18n.global.locale.value = 'ko' })
}

const t = (key: string): string => String(i18n.global.t(key))

describe('the label of a placed Palette card', () => {
  const research = DEFAULT_PALETTE_ITEMS.find((item) => item.id === 'research')!

  it('is made in the language of the placing moment, not of the selection', () => {
    speak('ko')
    const selected = paletteItemDefinition(research, t('gui.designer.palette.items.research'))
    expect(selected.label).toBe('조사')

    speak('ja')
    const spec = paletteNodeSpec(placedPaletteDefinition(selected, t))
    expect(spec.label).toBe(t('gui.designer.palette.items.research'))
    expect(spec.label).not.toBe('조사')
    expect(spec.paletteItemId).toBe('research')
    expect(spec.docType).toBe('N')

    speak('en')
    expect(paletteNodeSpec(placedPaletteDefinition(selected, t)).label).toBe(t('gui.designer.palette.items.research'))
  })

  it('keeps a custom card and an unknown item as they came', () => {
    const custom = { itemId: 'custom_1', category: 'workflow' as const, nodeKind: 'custom', docType: null, label: '내 카드', icon: 'x', accent: '#000', custom: true }
    speak('en')
    expect(placedPaletteDefinition(custom, t).label).toBe('내 카드')
    const unknown = { ...custom, itemId: 'gone_item', custom: false, label: '옛 라벨' }
    expect(placedPaletteDefinition(unknown, t).label).toBe('옛 라벨')
  })
})
