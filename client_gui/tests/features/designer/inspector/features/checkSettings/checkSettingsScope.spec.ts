import { describe, expect, it } from 'vitest'
import { checkSettingsView } from '@/features/designer/inspector/features/checkSettings/checkSettingsModel'

describe('the git scope of the check settings', () => {
  it('reads no stored merge mode as hold and a stored one as itself', () => {
    const node = (value: unknown) => ({ fields: { merge_mode: { value, stored: value !== null, default: null, choices: ['merge', 'commit', 'hold'] } } })
    expect(checkSettingsView({ node: node(null), pending: {}, card: true } as never).scope).toBe('hold')
    expect(checkSettingsView({ node: node('merge'), pending: {}, card: true } as never).scope).toBe('merge')
    expect(checkSettingsView({ node: null, pending: {}, card: true } as never).scope).toBeNull()
  })
})
