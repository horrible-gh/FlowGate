import { describe, expect, it } from 'vitest'
import { toRunGateState } from '@/features/document'
import { gateResult } from '@/features/designer/inspector/features/gateCard/gateCardModel'
import { gateBody, gateReceipt } from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'

describe('the publish state of a gate', () => {
  it.each([
    ['gate_conflict', 'conflict_review', false, false],
    ['gate_failed', 'recovery_required', true, true],
    ['gate_recovery', 'recovery_required', true, false],
    [null, 'publishing', false, false],
  ])('reads %s without inferring recovery controls', (phaseNote, key, retryable, cancelable) => {
    const gate = toRunGateState({
      decision_in_progress: true,
      job: { job_id: 'j', status: 'recovery_required', phase_note: phaseNote },
      recovery: { retryable, cancelable },
      decision: { status: 'accepted' },
    })!
    expect(gate.job?.phase_note).toBe(phaseNote)
    expect(gateResult({ status: 'open', gate }).key).toBe(key)
    expect(gate.recovery).toMatchObject({ retryable, cancelable })
    expect(gateResult({ status: 'open', gate }).archived).toBe(false)
  })

  it('waits for confirmation without a current receipt and displays a current successful rejection', () => {
    expect(gateResult({ status: 'open' }).key).toBe('before')
    expect(gateResult({ status: 'rejected' }).key).toBe('before')
    const attemptId = 'attempt_1'
    const rejectedGate = (receiptAttempt: string) => toRunGateState(gateBody({
      decision: { ...gateReceipt(receiptAttempt, false), result: 'rejected' },
    }))!
    expect(gateResult({ status: 'rejected', attemptId, gate: rejectedGate(attemptId) }).key).toBe('rejected')
    expect(gateResult({ status: 'rejected', attemptId, gate: rejectedGate('previous') }).key).toBe('before')
  })

  it('lights the archive chip only for the current successful receipt, also after a Time Machine', () => {
    const attemptId = 'attempt_1'
    const node = { status: 'done', attemptId, gate: gateBody({ archived: true, decision: gateReceipt(attemptId) }) as never }
    const gate = node.gate as Record<string, unknown>
    expect(gateResult(node).archived).toBe(true)
    const changes = [
      { status: 'open' },
      { gate: { ...gate, decision_in_progress: true } },
      { gate: { ...gate, decision: { ...gateReceipt(attemptId), attempt_id: 'previous' } } },
      { gate: { ...gate, decision: { ...gateReceipt(attemptId), archive_id: null } } },
      { gate: { ...gate, decision: { ...gateReceipt(attemptId), status: 'abandoned' } } },
    ]
    for (const change of changes) expect(gateResult({ ...node, ...change } as never).archived).toBe(false)
  })
})
