import { describe, expect, it } from 'vitest'
import messages from '@/features/designer/inspector/features/kindSwitch/messages'
import { kindSwitchFailureKey, type KindSwitchFailureKind } from '@/features/designer/inspector/features/kindSwitch/kindSwitchModel'

const FAILURES: readonly KindSwitchFailureKind[] = [
  'graph', 'ownership_conflict', 'decided', 'children', 'collision', 'disposed', 'running', 'conflict', 'invalid', 'forbidden', 'not_found', 'network', 'other',
]

const lookup = (tree: unknown, key: string) => key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], tree)

const KEYS = [
  'label', 'kinds.R', 'kinds.B', 'switch', 'switch_hint', 'badge_hint', 'menu_title',
  'reason.read_only_conflict', 'reason.read_only_revision', 'reason.read_only_archived', 'reason.disposed', 'reason.ai_running', 'reason.busy',
  ...FAILURES.map(kindSwitchFailureKey),
]

describe('kind switch strings', () => {
  it.each(['ko', 'en', 'ja'] as const)('%s has every key the rules and the screen use', (locale) => {
    for (const key of KEYS) expect(typeof lookup(messages[locale], key), `${locale} ${key}`).toBe('string')
  })

  it.each(['ko', 'en', 'ja'] as const)('%s keeps no confirmation strings because a pick switches at once', (locale) => {
    expect(lookup(messages[locale], 'confirm')).toBeUndefined()
  })

  it('carries no words of undecided features', () => {
    expect(JSON.stringify(messages)).not.toMatch(/메모|memo|AI 전달|ai_delivery|tsc|위임|delegat|전개|expand/i)
  })
})
