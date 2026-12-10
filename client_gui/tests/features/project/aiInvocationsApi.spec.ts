import { describe, expect, it } from 'vitest'
import { getAiInvocations, toAiInvocationsPage } from '@/features/project/aiInvocationsApi'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

const INVOCATIONS = 'GET /api/v1/flows/:flow/nodes/:node/ai-invocations'

function row(id = 'one', extra: Record<string, unknown> = {}) {
  return { inv_id: id, create_seq: 9, role: 'execution', purpose: 'result_write', role_source: 'card_explicit', requested_ai_id: 'requested-a', actual_ai: { id: 'actual-a', name: 'Historical AI' }, provider_match: 'different',
    provider_config: { exec_type: 'cli', kind: 'copilot', config_state: 'changed' },
    requested_model: { state: 'value', value: 'requested-model', reason: null },
    confirmed_model: { state: 'confirmed', values: ['reported-model'], coverage: 'partial', truncated: true, calls: { total: 3, reported: 1, absent: 1, unreadable: 0, failed: 1 }, bad_lines: 1, reason: null },
    compare: { status: 'partial', mismatch_found: true, reconciled: false }, result: 'succeeded', result_detail: null,
    link: { kind: 'review_of', prev_inv_id: 'earlier' }, started_at: 'start', ended_at: 'end', created_at: 'created', launch_no: 2, hop_no: 1, round_no: 3,
    ...extra }
}

function page(rows = [row()], next: unknown = null, available = true) {
  return { ok: true, available, invocations: rows, next_cursor: next }
}

describe('AI invocation read and normalization', () => {
  it('encodes both path segments and sends the default 50 plus the exact cursor pair', async () => {
    apiFake.on(INVOCATIONS, apiFake.ok(page()))
    await getAiInvocations('f/x', 'n #')
    await settle()
    expect(apiFake.requests[0]!.path).toBe('/api/v1/flows/f%2Fx/nodes/n%20%23/ai-invocations')
    expect(apiFake.requests[0]!.query).toEqual({ limit: '50' })
    await getAiInvocations('f/x', 'n #', { beforeSeq: 0, beforeInvId: 'last/id' })
    await settle()
    expect(apiFake.requests[1]!.path).toBe('/api/v1/flows/f%2Fx/nodes/n%20%23/ai-invocations')
    expect(apiFake.requests[1]!.query).toEqual({ limit: '50', before_seq: '0', before_inv_id: 'last/id' })
  })

  it('keeps server order and distinct evidence without exposing unlisted fields', () => {
    const normalized = toAiInvocationsPage(page([row('z'), row('a', { create_seq: 8, provider_fingerprint: 'excluded', unit_key_hash: 'excluded', cli_command: 'excluded' })], { before_seq: 8, before_inv_id: 'a' }))
    expect(normalized.invocations.map(item => item.invId)).toEqual(['z', 'a'])
    expect(normalized.nextCursor).toEqual({ beforeSeq: 8, beforeInvId: 'a' })
    expect(normalized.invocations[0]).toMatchObject({ requestedAiId: 'requested-a', actualAi: { id: 'actual-a', name: 'Historical AI' }, requestedModel: { value: 'requested-model' }, confirmedModel: { values: ['reported-model'], coverage: 'partial', truncated: true }, compare: { status: 'partial', reconciled: false }, configState: 'changed' })
    expect(JSON.stringify(normalized)).not.toContain('excluded')
  })
})
