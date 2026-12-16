import { describe, expect, it } from 'vitest'
import { settingsInstructionOmitted, settingsNodeRead, toSettingsNode } from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

// The card settings read the documents tab uses: GET /api/v1/flows/{flow_id}/nodes/{node_key}/settings, answered in
// camelCase, and whether the card omits its instruction (its instruction line is then not shown).

const SETTINGS = '/api/v1/flows/:flow/nodes/:node/settings'

/** A task card's settings as the server answers them. */
const RAW = {
  ok: true,
  server_ts: '2026-10-11T16:00:00+09:00',
  flow_id: 'f/1',
  node_key: 'gn a',
  card_kind: 'run',
  locked: false,
  fields: {
    instruction: { value: 'omit', stored: 'omit', default: 'use', choices: ['use', 'omit'] },
    run_ai: { value: null, stored: null, default: null, choices: null },
    time_limit_sec: { value: 14400, stored: null, default: 14400, choices: null },
  },
}

describe('card settings read', () => {
  it('reads the card’s settings from its route (path parts encoded) and answers them in camelCase', async () => {
    const route = apiFake.on(`GET ${SETTINGS}`, apiFake.ok(RAW))
    const node = await settingsNodeRead('f/1', 'gn a')
    expect(route.requests[0]!.path).toBe('/api/v1/flows/f%2F1/nodes/gn%20a/settings')
    expect(route.requests[0]!.query).toEqual({})
    expect(node).toEqual({
      cardKind: 'run',
      locked: false,
      fields: {
        instruction: { value: 'omit', stored: 'omit', default: 'use', choices: ['use', 'omit'] },
        run_ai: { value: null, stored: null, default: null, choices: null },
        time_limit_sec: { value: 14400, stored: null, default: 14400, choices: null },
      },
    })
  })

  it('a card without settings, a locked one and malformed answers read safely', () => {
    expect(toSettingsNode({ card_kind: null, locked: true, fields: {} })).toEqual({ cardKind: null, locked: true, fields: {} })
    expect(toSettingsNode(null)).toEqual({ cardKind: null, locked: false, fields: {} })
    expect(toSettingsNode({ fields: { instruction: 'omit' } }).fields.instruction).toEqual({ value: null, stored: null, default: null, choices: null })
  })

  it('the instruction is omitted only when its value is omit', () => {
    expect(settingsInstructionOmitted(toSettingsNode(RAW))).toBe(true)
    expect(settingsInstructionOmitted(toSettingsNode({ fields: { instruction: { value: 'use', default: 'use' } } }))).toBe(false)
    expect(settingsInstructionOmitted(toSettingsNode({ card_kind: 'requirement', fields: { delegation: { value: 'on' } } }))).toBe(false)
    expect(settingsInstructionOmitted(null)).toBe(false)
  })

  it('a refused read rejects (the caller keeps the line)', async () => {
    apiFake.on(`GET ${SETTINGS}`, httpError(404, { ok: false, error: { code: 'node_not_found' } }))
    await expect(settingsNodeRead('f', 'gn_x')).rejects.toBeTruthy()
  })
})
