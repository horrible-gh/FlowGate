import { describe, expect, it } from 'vitest'
import { runBelongsToChat } from '@/features/conversation/runAssessment'
import { runLookupFailure, runMembershipFailure } from '@/features/conversation/runRestoreDiagnostics'
import type { AiRunState } from '@/features/conversation/types'
import { COMPLETE_RUN, RUN_MISMATCHES } from '@testkit/seed/features/conversation/recoveryScenario'
import { RECOVERY_CHAT_A } from '@testkit/seed/features/conversation/recoverySession'

describe('run restore diagnostics', () => {
  it.each(RUN_MISMATCHES)('names the fields of a rejected run detail %j the way the membership check rejects it', (wrong, fields) => {
    const run = { ...COMPLETE_RUN, ...wrong }
    expect(runBelongsToChat(run, 'r1', RECOVERY_CHAT_A)).toBe(false)
    expect(runMembershipFailure(run, 'r1', RECOVERY_CHAT_A)).toEqual({ runId: 'r1', reason: 'membership_mismatch', fields })
  })

  it('keeps diagnostic fields consistent with the membership check for runs it accepts or rejects by the listed live chat', () => {
    const running: AiRunState = { ...COMPLETE_RUN, status: 'running', docRef: null }
    expect(runBelongsToChat(running, 'r1', RECOVERY_CHAT_A, RECOVERY_CHAT_A)).toBe(true)
    expect(runMembershipFailure(running, 'r1', RECOVERY_CHAT_A, RECOVERY_CHAT_A)).toMatchObject({ fields: [] })
    expect(runBelongsToChat({ ...COMPLETE_RUN, docRef: null }, 'r1', RECOVERY_CHAT_A, RECOVERY_CHAT_A)).toBe(false)
    expect(runMembershipFailure({ ...COMPLETE_RUN, docRef: null }, 'r1', RECOVERY_CHAT_A, RECOVERY_CHAT_A)).toMatchObject({ fields: ['docRef'] })
    expect(runBelongsToChat(COMPLETE_RUN, 'r1', RECOVERY_CHAT_A)).toBe(true)
    expect(runMembershipFailure(COMPLETE_RUN, 'r1', RECOVERY_CHAT_A)).toMatchObject({ fields: [] })
  })

  it.each([
    [new TypeError('secret URL'), 'type_error'],
    [new Error('secret body'), 'error'],
    [{ message: 'secret', response: { headers: { Authorization: 'secret' } } }, 'unknown'],
  ])('reports the fixed exception category %#, never the exception data', (error, kind) => {
    const failure = runLookupFailure('r1', error)
    expect(failure).toEqual({ runId: 'r1', reason: 'request_error', kind })
    expect(JSON.stringify(failure)).not.toContain('secret')
  })
})
