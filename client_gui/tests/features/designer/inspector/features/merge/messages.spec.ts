import { describe, expect, it } from 'vitest'
import messages from '@/features/designer/inspector/features/merge/messages'

const NO_COUNT_KEYS = [
  'auto.exhausted_title_nocount',
  'auto.no_hunks',
  'auto.reason_raw',
  'catching_up.resolving_nocount',
  'catching_up.steps.found_nocount',
  'catching_up.steps.resolve_nocount',
  'needs_choice.both_nocount',
]

const textAt = (tree: unknown, path: string): unknown =>
  path.split('.').reduce<unknown>((node, key) => (node && typeof node === 'object' ? (node as Record<string, unknown>)[key] : undefined), tree)

describe('merge messages', () => {
  it('has every no-count sentence in Korean, English and Japanese, none of them asking for a count', () => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      for (const key of NO_COUNT_KEYS) {
        const text = textAt(messages[locale], key)
        expect(typeof text).toBe('string')
        expect(text as string).not.toBe('')
        expect(text as string).not.toContain('{count}')
      }
    }
  })
})
