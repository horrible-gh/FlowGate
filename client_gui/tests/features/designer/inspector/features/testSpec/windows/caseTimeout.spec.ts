// A code case carries its own time limit. The case window shows the limit under the check (code only), a new case starts at
// the user's own limit (else 5 minutes), an untouched limit is sent as stored, and the scenario view hands each code case's
// limit (its own, else its card's earlier value) to the windows.
import { describe, expect, it } from 'vitest'
import { testSpecCasePayload, toTestSpecCaseDetail, toTestSpecView, type TestSpecCaseDetail } from '@/features/document'
import { CASE_TIMEOUT, NEW_CASE_TIMEOUT, addedCase, caseDraft, executionEntry, mergeCase, newCaseDraft, syncNewCaseTimeout, timeoutChanged } from '@/features/designer/inspector/features/testSpec/windows/scenarioWindowModel'

const raw = (id: string, extra: Record<string, unknown> = {}) => ({ case_id: id, title: id, procedure: 'p', expected: 'e', check: 'code',
  checker: null, execution_mode: 'automated', required: true, run_command: 'echo ok', ...extra })
const detail = (id: string, extra: Record<string, unknown> = {}) => toTestSpecCaseDetail(raw(id, extra)) as TestSpecCaseDetail

describe('a code case time limit', () => {
  it('is read from the case and sent back only when written', () => {
    const own = detail('TC-1', { timeout_sec: 600 }), none = detail('TC-2')
    expect(own.fields.timeoutSec).toBe(600)
    expect(none.fields.timeoutSec).toBeNull()
    expect(testSpecCasePayload(own).timeout_sec).toBe(600)
    expect('timeout_sec' in testSpecCasePayload(none)).toBe(false)
  })

  it('the view carries the limit each code case runs with', () => {
    const view = toTestSpecView({ doc_id: 'ts', kind: 'TS', contract_version: 2, cases: [raw('TC-1')], case_capabilities: {}, case_timeouts: { 'TC-1': 300, 'TC-2': 'x' } })
    expect(view.caseTimeouts).toEqual({ 'TC-1': 300 })
  })

  it('a new case starts at the card time per verification and is saved without a limit unless it was changed', () => {
    // A new case shows the card's ⚙ verify_run_sec (2 minutes until it is read); an existing case's fallback is 2 minutes too.
    expect([NEW_CASE_TIMEOUT, CASE_TIMEOUT]).toEqual([120, { min: 60, max: 1800, default: 120 }])
    expect(newCaseDraft([], null, 'ts', 600).timeout_sec).toBe(600)
    expect([newCaseDraft([], null, 'ts', 10).timeout_sec, newCaseDraft([], null, 'ts', 99999).timeout_sec]).toEqual([60, 1800])
    const draft = newCaseDraft([], null, 'ts')
    expect(draft.timeout_sec).toBe(120)
    draft.title = 'n'; draft.procedure = 'p'; draft.expected = 'e'; draft.run_command = 'echo ok'
    // untouched: no limit of its own, so the run takes the card's value (server automatic_case_timeout).
    expect('timeout_sec' in addedCase([], draft).at(-1)!).toBe(false)
    draft.timeout_sec = 900
    expect(addedCase([], draft).at(-1)?.timeout_sec).toBe(900)
    draft.check = 'manual'
    expect(addedCase([], draft).at(-1)?.timeout_sec).toBeUndefined()
  })

  it('an untouched new case follows the card value once it is read; a changed one keeps its own', () => {
    const draft = newCaseDraft([], null, 'ts')
    syncNewCaseTimeout(draft, null)
    expect([draft.timeout_sec, draft.timeoutShown]).toEqual([120, 120])
    syncNewCaseTimeout(draft, 600)
    expect([draft.timeout_sec, draft.timeoutShown, timeoutChanged(draft)]).toEqual([600, 600, false])
    syncNewCaseTimeout(draft, 99999)
    expect(draft.timeout_sec).toBe(1800)
    draft.timeout_sec = 300
    syncNewCaseTimeout(draft, 600)
    expect([draft.timeout_sec, timeoutChanged(draft)]).toEqual([300, true])
  })

  it('records each execution: broken as BLOCKED without a reason, skipped as a skip with its reason', () => {
    expect(executionEntry('TC-1', 'done')).toEqual({ case_id: 'TC-1', result: 'pass' })
    expect(executionEntry('TC-1', 'not_run')).toEqual({ case_id: 'TC-1', result: 'not_run' })
    expect(executionEntry('TC-1', 'broken', 'ignored')).toEqual({ case_id: 'TC-1', status: 'BLOCKED' })
    expect(executionEntry('TC-1', 'skipped', 'No device')).toEqual({ case_id: 'TC-1', result: 'skip', skip_reason: 'No device' })
  })

  it('an existing case opens with its own limit, else the one it runs with; an untouched one is sent as stored', () => {
    const cases = [detail('TC-1', { timeout_sec: 600 }), detail('TC-2')]
    const own = caseDraft(cases[0], cases, null, 'ts', 300)
    expect([own.timeout_sec, timeoutChanged(own)]).toEqual([600, false])
    expect(mergeCase(cases, own)[0].timeout_sec).toBe(600)
    const legacy = caseDraft(cases[1], cases, null, 'ts', 300)
    expect([legacy.timeout_sec, timeoutChanged(legacy)]).toEqual([300, false])
    // untouched: the case still has no limit of its own (it keeps running with its card's code run time)
    expect(mergeCase(cases, legacy)[1].timeout_sec).toBeUndefined()
    legacy.timeout_sec = 1200
    expect(timeoutChanged(legacy)).toBe(true)
    expect(mergeCase(cases, legacy)[1].timeout_sec).toBe(1200)
    expect(caseDraft(cases[1], cases, null, 'ts').timeout_sec).toBe(120)
  })

  it('a case made manual drops its limit', () => {
    const cases = [detail('TC-1', { timeout_sec: 600 })]
    const draft = caseDraft(cases[0], cases, null, 'ts')
    draft.check = 'manual'
    expect(timeoutChanged(draft)).toBe(false)
    expect(mergeCase(cases, draft)[0].timeout_sec).toBeUndefined()
  })
})
