import { describe, expect, it } from 'vitest'
import { checkSettingsView } from '@/features/designer/inspector/features/checkSettings/checkSettingsModel'
import { testRunSettingsView } from '@/features/designer/inspector/features/testRunSettings/testRunSettingsModel'

describe('settings views of a Node without a card', () => {
  const NONE = { card: false, node: null, pending: {}, readOnly: null, placing: false, disposed: false, failure: null } as const

  it('knows no test run counts and nothing about check settings', () => {
    expect(testRunSettingsView(null)).toEqual({ modes: { automated: null, manual: null, external: null } })
    expect(checkSettingsView({ ...NONE, branches: [] })).toMatchObject({
      usage: null,
      scope: null,
      target: null,
      targetOptions: [],
      archive: false,
      push: null,
      keepBranch: null,
      connected: false,
      reason: 'git.unconnected',
      failures: {},
    })
  })
})
