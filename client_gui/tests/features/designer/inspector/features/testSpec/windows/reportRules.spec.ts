// The report window's rules, as pure functions of the server's view: which cases are confirmation targets and in which
// mode, how decided cases leave the list, the keys and the next pending case, the primary action of each cause, the
// keyboard's gate, the reason check, the previous result's stored record, a full run, and a rerun's outcome and number.
import { describe, expect, it } from 'vitest'
import {
  reportDefaultFilter, reportDefects, reportGate, reportItems, reportKeyAction, reportLegend, reportMode, reportMove, reportNextPending,
  reportPrimary, reportReasonReady, reportRerunOutcome, reportRunNumber, reportSelection, reportTagKey, reportVisible,
  type ReportDecision, type ReportKeyFacts,
} from '@/features/designer/inspector/features/testSpec/windows/reportWindowModel'
import { testCardPresentation } from '@/features/designer/inspector/features/testSpec/testSpecModel'
import { toTestSpecView } from '@/features/document'
import { liveRun } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { confirmView, staleView } from '@testkit/seed/features/designer/inspector/features/testSpec/reportFixtures'

const facts = (raw = confirmView()) => {
  const view = toTestSpecView(raw)
  return { view, cases: view.details!.cases, rows: view.details!.rows, presentation: testCardPresentation(view, null, view.details!.rows) }
}

describe('the report window rules: the confirmation targets', () => {
  it('lists confirmation targets, the gate and the default filter of each mode', () => {
    const { view, cases, rows, presentation } = facts()
    expect(presentation.stage).toBe(5); expect(reportMode(presentation)).toBe('confirm')
    const items = reportItems(view, cases, rows, presentation)
    expect(items.map((item) => [item.caseId, item.state, item.pending, item.manualCheck])).toEqual([['TC-1', 'fail', true, false], ['TC-2', 'blocked', true, false], ['TC-3', 'not_run', true, true]])
    expect(reportGate(items).map((item) => item.caseId)).toEqual(['TC-1', 'TC-2'])
    expect(reportLegend(items)).toMatchObject({ pass: 0, fail: 1, blocked: 1, not_run: 1 })
    expect(reportDefaultFilter('confirm', items)).toBe('flagged'); expect(reportDefaultFilter('complete', [])).toBe('all')
    expect(reportTagKey('previous', 'cancelled')).toBe('tag_previous_cancelled'); expect(reportTagKey('confirm', 'done')).toBe('tag_confirm')
  })

  it('splits decided cases into implementation defects and the rest, and decided cases leave the pending list', () => {
    const { view, cases, rows, presentation } = facts()
    const decisions: ReportDecision[] = [
      { caseId: 'TC-1', cause: 'impl', reason: null, by: 'a', at: null },
      { caseId: 'TC-2', cause: 'pass', reason: 'flaky server', by: 'a', at: null },
      { caseId: 'TC-3', cause: 'manualF', reason: null, by: 'a', at: null },
    ]
    const items = reportItems(view, cases, rows, presentation, decisions)
    expect(items.every((item) => !item.pending)).toBe(true)
    const { defects, others } = reportDefects(items)
    expect(defects.map((item) => item.caseId)).toEqual(['TC-1', 'TC-3']); expect(others.map((item) => item.caseId)).toEqual(['TC-2'])
    expect(reportVisible(items, 'complete', 'flagged')).toHaveLength(3)
  })

  it('J/K clamp in the listed cases and the next pending case goes once around from the current one', () => {
    const { view, cases, rows, presentation } = facts()
    const items = reportItems(view, cases, rows, presentation)
    expect(reportMove(items, 'TC-1', 1)).toBe('TC-2'); expect(reportMove(items, 'TC-3', 1)).toBe('TC-3'); expect(reportMove(items, 'TC-1', -1)).toBe('TC-1')
    expect(reportMove(items, 'missing', 1)).toBe('TC-1'); expect(reportMove([], null, 1)).toBeNull()
    expect(reportNextPending(items, 'TC-3')).toBe('TC-1'); expect(reportNextPending(items, 'TC-1')).toBe('TC-2')
    expect(reportSelection(items, 'gone')).toBe('TC-1')
  })

  it('the primary action is rerun for an environment cause, confirm otherwise, none for human checks, human mode and retries', () => {
    const { view, cases, rows, presentation } = facts()
    const [failed, , manual] = reportItems(view, cases, rows, presentation)
    expect(reportPrimary(failed, 'ai', 'env')).toBe('rerun'); expect(reportPrimary(failed, 'ai', null)).toBe('confirm')
    expect(reportPrimary(failed, 'human', 'env')).toBeNull(); expect(reportPrimary(manual, 'ai', null)).toBeNull()
    expect(reportPrimary({ ...failed, retrying: true }, 'ai', 'env')).toBeNull()
  })

  it('the keyboard works only in an open, restored window and never while typing or inside another window', () => {
    const on: ReportKeyFacts = { key: 'j', open: true, minimized: false, modifier: false, typing: false, otherWindow: false, onButton: false }
    expect(reportKeyAction(on)).toBe('next'); expect(reportKeyAction({ ...on, key: 'ArrowUp' })).toBe('prev'); expect(reportKeyAction({ ...on, key: 'Enter' })).toBe('primary')
    expect(reportKeyAction({ ...on, typing: true })).toBeNull(); expect(reportKeyAction({ ...on, minimized: true })).toBeNull()
    expect(reportKeyAction({ ...on, open: false })).toBeNull(); expect(reportKeyAction({ ...on, otherWindow: true })).toBeNull()
    expect(reportKeyAction({ ...on, key: 'Enter', onButton: true })).toBeNull(); expect(reportKeyAction({ ...on, key: 'Escape', typing: true })).toBe('escape')
  })

  it('a blank reason is not ready', () => {
    expect(reportReasonReady('')).toBe(false); expect(reportReasonReady('   ')).toBe(false); expect(reportReasonReady(' flaky ')).toBe(true)
  })
})

describe('the report window rules: a previous result, a full run and a rerun', () => {
  it('a previous result is its stored record: stale effective NOT_RUN rows and the current scenario are not mixed in', () => {
    // describe_test_document on a stale basis without a valid run: effective NOT_RUN rows, the stored record keeps its FAIL.
    const view = toTestSpecView(staleView())
    const presentation = testCardPresentation(view, null, view.details!.rows)
    expect(presentation.stage).toBe(3); expect(reportMode(presentation)).toBe('previous')
    expect(view.details!.rows.map((row) => row.status)).toEqual(['NOT_RUN', 'NOT_RUN', 'NOT_RUN'])
    const items = reportItems(view, view.details!.cases, view.details!.rows, presentation)
    expect(items.map((item) => [item.caseId, item.state, item.actual])).toEqual([['TC-1', 'fail', 'Old failure'], ['TC-2', 'pass', 'ok'], ['TC-3', 'not_run', null]])
    expect(items[0].evidence.map((item) => item.value)).toEqual(['old.log'])
    expect(reportGate(items).map((item) => item.caseId)).toEqual(['TC-1'])
    expect(items.some((item) => item.flagged || item.pending)).toBe(false)
  })

  it('after a rewrite the previous result keeps deleted cases and its own fields for a reused ID', () => {
    const view = toTestSpecView(staleView({ cases: [{ case_id: 'TC-1', title: 'New expiry', category: 'normal', requirement: 'R §9', execution_mode: 'automated', required: false, procedure: 'Run', expected: 'New notice', check_points: 'c', automation_ref: 'tests/new.py::test_9' }] }))
    const items = reportItems(view, view.details!.cases, view.details!.rows, testCardPresentation(view, null, view.details!.rows))
    expect(items.map((item) => item.caseId)).toEqual(['TC-1', 'TC-2', 'TC-3'])
    expect(items[0]).toMatchObject({ title: 'Old expiry', expected: 'Old notice', required: true, requirement: null, runCommand: null, status: 'FAIL' })
  })

  it('a full run shows no earlier verdict, actual or evidence as its own', () => {
    const raw = confirmView({ active_run: liveRun('run-all', { selected_case_ids: ['TC-1', 'TC-2'], reported_case_ids: [], created_at: '2026-10-11T10:00:00Z' }) })
    const view = toTestSpecView(raw)
    const items = reportItems(view, view.details!.cases, view.details!.rows, testCardPresentation(view, null, view.details!.rows))
    expect(items.map((item) => [item.state, item.status, item.actual, item.evidence.length])).toEqual([['running', null, null, 0], ['running', null, null, 0], ['queued', null, null, 0]])
  })

  it('a rerun is judged when it ends and the shown run is numbered by its own place in the run list', () => {
    const { view, cases, rows, presentation } = facts()
    const items = reportItems(view, cases, rows, presentation)
    expect(reportRerunOutcome(items, 'TC-1', true)).toBe('running')
    expect(reportRerunOutcome(items.map((item) => (item.caseId === 'TC-1' ? { ...item, retrying: true } : item)), 'TC-1', false)).toBe('running')
    expect(reportRerunOutcome(items, 'TC-1', false)).toBe('kept')
    expect(reportRerunOutcome(items.map((item) => (item.caseId === 'TC-1' ? { ...item, status: 'PASS', state: 'pass' as const, flagged: false, pending: false } : item)), 'TC-1', false)).toBe('passed')
    const history = [{ runId: 'tr_3' }, { runId: 'tr_2' }, { runId: 'tr_1' }]
    expect(reportRunNumber(history, 'tr_2')).toBe(2); expect(reportRunNumber(history, 'tr_3')).toBe(3); expect(reportRunNumber(history, 'gone')).toBeNull()
  })
})
