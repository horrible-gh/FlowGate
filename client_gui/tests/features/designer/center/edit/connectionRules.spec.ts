import { describe, expect, it } from 'vitest'
import { checkConnection } from '@/features/designer/center/edit/connectionRules'
import { draftModel } from '@testkit/seed/features/designer/center/edit/draftFixtures'

describe('connection pre-check', () => {
  it('refuses non-draft ends and duplicates, warns about undecided structures', () => {
    const m = draftModel(['gn_a', 'gn_b', 'gn_c'], [['gn_a', 'gn_b']])
    expect(checkConnection(m, 'doc:x', 'gn_a')).toEqual({ ok: false, reason: 'not_editable' })
    expect(checkConnection(m, 'gn_a', 'gn_b')).toEqual({ ok: false, reason: 'duplicate' })
    expect(checkConnection(m, 'gn_b', 'gn_c')).toEqual({ ok: true, warnings: [] })
    expect(checkConnection(m, 'gn_a', 'gn_c')).toEqual({ ok: true, warnings: ['branch'] })
    expect(checkConnection(m, 'gn_c', 'gn_b')).toEqual({ ok: true, warnings: ['join'] })
    expect(checkConnection(m, 'gn_b', 'gn_a')).toEqual({ ok: true, warnings: ['cycle'] })
    // a card connected to itself is refused (never drawn, always a `cycle` error).
    expect(checkConnection(m, 'gn_c', 'gn_c')).toEqual({ ok: false, reason: 'self_edge' })
  })
})
