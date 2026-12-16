import { describe, expect, it } from 'vitest'
import { gateActions, gateDecisionReason } from '@/features/designer/inspector/features/gateCard/gateCardModel'
import messages from '@/features/designer/inspector/features/gateCard/messages'

// A gate whose earlier approval is still held, and one that is not held.
const held = (extra: Record<string, unknown> = {}, recovery: Record<string, unknown> | null = null) => ({
  decision: null, decision_in_progress: true, can_decide: false, settings_locked: true, archived: false, recovery_reset_required: false,
  job: null, recovery, ...extra,
})
const plain = (over: Record<string, unknown>) => ({
  decision: null, decision_in_progress: false, can_decide: false, settings_locked: false, archived: false,
  recovery_reset_required: false, recovery: null, job: null, ...over,
})
const runOf = (gate: unknown, status = 'idle', nodeKey = 'g1') => ({ status, nodes: [{ nodeKey, status: 'open', gate: gate as never }] })
const reasonOf = (gate: unknown) => gateDecisionReason({ nodeId: 'g1', readOnly: null }, runOf(gate), false)
const failed = { decision_id: 'd1', decision_version: 7, status: 'failed', retryable: true, cancelable: true, resolvable: false, evidence_version: 1, evidence_refs: [], phase: 'merge', error_code: 'merge_conflict_aborted' }

describe('the reason of a gate approval that is blocked by an earlier approval', () => {
  it('says the failed approval must be cancelled first, not in progress', () => {
    expect(reasonOf(held({}, failed))).toBe('reason.old_approval_failed')
    expect(reasonOf(held({}, { ...failed, status: 'recovery_required', error_code: 'push_timeout' }))).toBe('reason.old_approval_failed')
  })

  it('keeps in progress for work that is still going on and for a held decision without a failure', () => {
    expect(reasonOf(held())).toBe('reason.decision_in_progress')
    expect(reasonOf(held({ git_active: true }, { ...failed, status: 'accepted' }))).toBe('reason.decision_in_progress')
    expect(reasonOf(held({}, { ...failed, status: 'accepted', error_code: null }))).toBe('reason.decision_in_progress')
  })

  it('keeps conflict for a conflict review that is open', () => {
    const job = { job_id: 'j', status: 'running', phase_note: 'gate_conflict', last_error_code: null }
    expect(reasonOf(held({ job }, failed))).toBe('reason.conflict')
  })

  it('keeps the approve action visible but off with the old approval reason', () => {
    const facts = { docId: null, docType: null, docReviewStatus: null, docStatus: null, nodeType: 'gate', cardDocuments: [], nodeId: 'g1', readOnly: null } as never
    expect(gateActions(facts, runOf(held({}, failed)) as never).confirm).toEqual({ visible: true, enabled: false, reason: 'reason.old_approval_failed' })
  })

  it('names a held decision parked on a conflict, still running, or not decidable yet', () => {
    const parked = { job_id: 'j', status: 'recovery_required', phase: null, phase_note: 'gate_conflict', last_error_code: 'gate_conflict' }
    const reason = (over: Record<string, unknown>) => gateDecisionReason({ nodeId: 'g1', readOnly: null }, runOf(plain(over), 'running'), false)
    expect(reason({ decision_in_progress: true, job: parked })).toBe('reason.conflict')
    expect(reason({ decision_in_progress: true })).toBe('reason.decision_in_progress')
    expect(reason({})).toBe('reason.not_open')
    expect(reason({ can_decide: true })).toBeNull()
  })
})

describe('the held approval texts', () => {
  it.each(['ko', 'en', 'ja'] as const)('exist in %s', (locale) => {
    const text = messages[locale] as { reason: { old_approval_failed: string }; old_approval: { open: string } }
    expect(text.reason.old_approval_failed).toBeTruthy()
    expect(text.old_approval.open).toBeTruthy()
  })
})
