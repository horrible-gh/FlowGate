import { describe, expect, it } from 'vitest'
import {
  workPlanCardAiRunning, workPlanCardTarget, workPlanLockReason, workPlanSubmitFailure, workPlanSubmitState,
  type WorkPlanRunCard, type WorkPlanSubmitInput,
} from '@/features/workPlanWindow/workPlanEditModel'
import { PLAN_DOC, PLAN_FLOW } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'

// The model of a work plan a person writes while its Flow runs: which plan is its run card's own, its content lock,
// the [Submit] state and why a [Submit] was refused.
const own = (fields: Partial<WorkPlanRunCard> = {}): WorkPlanRunCard => ({
  flowId: PLAN_FLOW,
  nodeKey: 'gn_wp',
  status: 'open',
  resultDocId: null,
  runningExecutionCount: 0,
  lineDocId: PLAN_DOC,
  conflict: false,
  ...fields,
})

describe('the run card’s own plan', () => {
  it('workPlanCardTarget: open with no result and the plan on its line → write; in review with the plan as its result → revise', () => {
    expect(workPlanCardTarget(PLAN_DOC, own())).toBe('write')
    expect(workPlanCardTarget(PLAN_DOC, own({ resultDocId: `${PLAN_FLOW}.0009-WP` }))).toBeNull()
    expect(workPlanCardTarget(PLAN_DOC, own({ lineDocId: `${PLAN_FLOW}.0009-WP` }))).toBeNull()
    expect(workPlanCardTarget(PLAN_DOC, own({ status: 'review', resultDocId: PLAN_DOC }))).toBe('revise')
    expect(workPlanCardTarget(PLAN_DOC, own({ status: 'review', resultDocId: `${PLAN_FLOW}.0009-WP` }))).toBeNull()
    for (const status of ['pending', 'done', null]) expect(workPlanCardTarget(PLAN_DOC, own({ status })), String(status)).toBeNull()
    expect(workPlanCardTarget(PLAN_DOC, null)).toBeNull()
  })

  it('workPlanLockReason: the card’s plan ignores the revision view, the run lock and the Flow’s AI run; the conflict and its own AI lock it', () => {
    const base = { external: null, aiRunning: false, uploadGuarded: false, editable: true, editLockedReason: null } as const
    const free = { conflict: false, aiRunning: false }
    for (const external of ['read_only', 'run_locked'] as const) {
      expect(workPlanLockReason({ ...base, external, card: free }), external).toBeNull()
      // Any other plan: as before.
      expect(workPlanLockReason({ ...base, external }), external).toBe(external)
    }
    expect(workPlanLockReason({ ...base, aiRunning: true, card: free })).toBeNull()
    expect(workPlanLockReason({ ...base, aiRunning: true })).toBe('ai_running')
    expect(workPlanLockReason({ ...base, external: 'read_only', card: { conflict: true, aiRunning: false } })).toBe('read_only')
    expect(workPlanLockReason({ ...base, external: 'run_locked', card: { conflict: false, aiRunning: true } })).toBe('ai_running')
    // The server's verdict, an upload and a refused save still lock it.
    expect(workPlanLockReason({ ...base, card: free, uploadGuarded: true })).toBe('upload')
    expect(workPlanLockReason({ ...base, card: free, editable: false, editLockedReason: 'final_approved' })).toBe('final_approved')
    expect(workPlanLockReason({ ...base, card: free, refused: 'disposed' })).toBe('disposed')
    expect(workPlanLockReason({ ...base, card: null, external: 'read_only' })).toBe('read_only')
  })

  it('workPlanCardAiRunning: its running executions or a document AI run on the plan', () => {
    expect(workPlanCardAiRunning(own(), false)).toBe(false)
    expect(workPlanCardAiRunning(own({ runningExecutionCount: 1 }), false)).toBe(true)
    expect(workPlanCardAiRunning(own(), true)).toBe(true)
  })

  it('workPlanSubmitState: write on the open card, mark_revised on a rejected plan; never with unsaved edits or a lock', () => {
    const input: WorkPlanSubmitInput = { target: 'write', docReviewStatus: null, lockReason: null, inputsLocked: false, dirty: false, busy: false }
    expect(workPlanSubmitState(input)).toEqual({ visible: true, enabled: true, action: 'write', reason: null })
    expect(workPlanSubmitState({ ...input, dirty: true })).toEqual({ visible: true, enabled: false, action: 'write', reason: 'submit.reason.dirty' })
    expect(workPlanSubmitState({ ...input, lockReason: 'ai_running', inputsLocked: true }).reason).toBe('lock.ai_running')
    expect(workPlanSubmitState({ ...input, busy: true, inputsLocked: true }).reason).toBe('submit.reason.busy')
    expect(workPlanSubmitState({ ...input, target: 'revise', docReviewStatus: 'rejected' })).toEqual({
      visible: true, enabled: true, action: 'mark_revised', reason: null,
    })
    expect(workPlanSubmitState({ ...input, target: 'revise', docReviewStatus: 'pending_review' }).visible).toBe(false)
    expect(workPlanSubmitState({ ...input, target: null }).visible).toBe(false)
  })

  it('workPlanSubmitFailure: empty, its own AI, already submitted, another AI (423), the card moved on, forbidden, network', () => {
    expect(workPlanSubmitFailure({ status: 422, code: 'invalid_request', reason: 'empty_body' })).toBe('empty')
    expect(workPlanSubmitFailure({ status: 409, code: 'node_ai_working' })).toBe('ai_working')
    expect(workPlanSubmitFailure({ status: 409, code: 'node_token_unavailable' })).toBe('taken')
    expect(workPlanSubmitFailure({ status: 409, code: 'slot_has_document' })).toBe('taken')
    expect(workPlanSubmitFailure({ status: 423, code: 'GROUP_AI_RUN_LOCKED' })).toBe('ai_running')
    expect(workPlanSubmitFailure({ status: 409, code: null })).toBe('conflict')
    expect(workPlanSubmitFailure({ status: 403, code: 'flow_access_denied' })).toBe('forbidden')
    expect(workPlanSubmitFailure({ status: null, code: null, network: true })).toBe('network')
    expect(workPlanSubmitFailure({ status: 500, code: null })).toBe('other')
  })
})
