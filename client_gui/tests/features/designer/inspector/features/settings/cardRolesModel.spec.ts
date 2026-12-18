import { describe, expect, it } from 'vitest'
import { AI_FIELDS, cardRoleRows, instructionWritten, SETTINGS_FIELDS } from '@/features/designer/inspector/features/settings/cardRolesModel'
import type { CardAiRoles } from '@/features/document'
import { cardRoles } from '@testkit/seed/features/ai/roleReplies'

// A card whose three roles are all assigned, each to its own AI.
function assignedRoles(): CardAiRoles {
  const row = (providerId: string) => ({
    state: 'assigned_ok',
    outcome: 'ai',
    source: 'card',
    legacyFlag: false,
    providerId,
    displayName: providerId,
    cause: null,
    selected: { kind: 'assigned', providerId },
  })
  return { roles: { instruction: row('aip_i'), execution: row('aip_e'), review: row('aip_r') }, options: [], optionsState: 'ok' } as unknown as CardAiRoles
}

const line = (slot: string, hasBody?: boolean, docId: string | null = 'doc_t') => ({ slot, docId, ...(hasBody === undefined ? {} : { hasBody }) })

describe('card role rows', () => {
  it('reads a written body from the instruction line only', () => {
    expect(instructionWritten([line('instruction', true)])).toBe(true)
    expect(instructionWritten([line('instruction', false)])).toBe(false)
    // A body flag that was not sent claims nothing.
    expect(instructionWritten([line('instruction')])).toBe(false)
    expect(instructionWritten([line('instruction', true, null)])).toBe(false)
    expect(instructionWritten([line('report', true)])).toBe(false)
    expect(instructionWritten(null)).toBe(false)
  })

  it('shows a written instruction as not used and held, keeping the stored value and the other rows', () => {
    const data = assignedRoles()
    const before = structuredClone(data)
    const rows = cardRoleRows(data, 'use', {}, true)
    expect(rows.map((row) => [row.role, row.held, row.written])).toEqual([['instruction', true, true], ['execution', false, false], ['review', false, false]])
    expect(rows[0]!.selected).toEqual({ kind: 'not_used' })
    expect(rows[1]!.selected).toEqual({ kind: 'assigned', providerId: 'aip_e' })
    expect(data).toEqual(before)
  })

  it('shows the stored instruction AI again once the instruction is empty', () => {
    const rows = cardRoleRows(assignedRoles(), 'use', {}, false)
    expect(rows[0]).toMatchObject({ held: false, written: false, selected: { kind: 'assigned', providerId: 'aip_i' } })
  })

  it('uses the selected value only, never copies the outcome or preserved values into the control, and holds an omitted instruction', () => {
    const roles = cardRoles()
    const before = structuredClone(roles)
    expect(cardRoleRows(roles, 'use')[0]).toMatchObject({ role: 'instruction', selected: null, legacyFlag: true, providerId: 'old', held: false })
    expect(cardRoleRows(roles, 'omit').map((row) => [row.role, row.held])).toEqual([['instruction', true], ['execution', false], ['review', false]])
    expect(roles).toEqual(before)
    expect(SETTINGS_FIELDS).toEqual({ run: ['instruction'], test: ['instruction', 'result_cause', 'follow_scope'], plan: ['pre_instruction_auto'] })
    expect(AI_FIELDS.test).toEqual(['review_count', 'review_basis', 'after_review_exhausted', 'instruction_review_ai', 'instruction_review_count', 'time_limit_sec', 'restart', 'verify_run_sec'])
    // a test card's AI tab is a work card's, without the maximum verification count.
    expect(AI_FIELDS.test).toEqual(AI_FIELDS.run.filter((field) => field !== 'verify_max_runs'))
  })
})
