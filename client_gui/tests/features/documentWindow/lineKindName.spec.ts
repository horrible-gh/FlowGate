import { describe, expect, it } from 'vitest'
import { lineKindName } from '@/features/documentWindow/lineKindName'

// The kind name a window shows: the key in the current language, else the name the line came with. A translated name is
// never looked up backwards to guess its kind.

const KEY = 'gui.inspector.taskCard.slot.instruction'

const catalogOf = (messages: Record<string, string>) => ({
  t: (key: string) => messages[key] ?? key,
  te: (key: string) => key in messages,
})

describe('lineKindName', () => {
  const ko = catalogOf({ [KEY]: '지시서' })
  const en = catalogOf({ [KEY]: 'Instruction' })

  it('shows the key in the current language, so a language switch changes it', () => {
    const line = { name: '지시서 (옛 이름)', nameKey: KEY }

    expect(lineKindName(line, ko.t, ko.te)).toBe('지시서')
    expect(lineKindName(line, en.t, en.te)).toBe('Instruction')
  })

  it.each([
    ['has no key', { name: '지시서' }],
    ['has an empty key', { name: '지시서', nameKey: null }],
    ['has a key the catalog does not have', { name: '지시서', nameKey: 'gui.no.such.key' }],
  ])('shows the name as it came when the line %s', (_case, line) => {
    expect(lineKindName(line, en.t, en.te)).toBe('지시서')
  })

  it('does not guess the kind from a translated name', () => {
    expect(lineKindName({ name: 'Instruction', nameKey: null }, ko.t, ko.te)).toBe('Instruction')
    expect(lineKindName({ name: '지시서' }, en.t, en.te)).toBe('지시서')
  })
})
