// The report window's fixtures: three cases (two failing or blocked, one human check), the rows of a confirmation, a
// complete run, a previous result on a stale basis, and a rerun of the failing cases. Each builder returns the TS view
// the server answers with; `replaceView` puts it into the card's server.
import { tsDocument, counts, runRow } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'

export const REPORT_CASES = [
  { case_id: 'TC-1', title: 'Expiry notice', category: 'normal', requirement: 'R §1', execution_mode: 'automated', required: true, procedure: 'Run', expected: 'Notice shown', check_points: 'c', automation_ref: 'tests/test_auth.py::test_1' },
  { case_id: 'TC-2', title: 'Other device', category: 'normal', requirement: 'R §2', execution_mode: 'automated', required: true, procedure: 'Run', expected: 'Alert', check_points: 'c', automation_ref: 'tests/test_auth.py::test_2' },
  { case_id: 'TC-3', title: 'Mobile layout', category: 'normal', requirement: 'R §3', execution_mode: 'manual', required: false, procedure: 'Look', expected: 'Fits', check_points: 'c' },
]

/** The rows of a confirmation: TC-1 failed with evidence, TC-2 blocked. */
export const REPORT_ROWS = [
  { case_id: 'TC-1', status: 'FAIL', actual: 'No notice', evidence: [{ kind: 'log', value: 'log_tc1.txt' }] },
  { case_id: 'TC-2', status: 'BLOCKED', actual: 'Server timeout', evidence: [] },
]

/** The stored record of a previous run, as describe_test_document shapes it (case_no / case_title / case_status …). */
export const STORED = [
  { case_no: 'TC-1', case_title: 'Old expiry', case_status: 'FAIL', expect: 'Old notice', actual: 'Old failure', evidence: [{ kind: 'log', value: 'old.log' }], required: true, execution_mode: 'automated' },
  { case_no: 'TC-2', case_title: 'Other device', case_status: 'PASS', expect: 'Alert', actual: 'ok', evidence: [], required: true, execution_mode: 'automated' },
  { case_no: 'TC-3', case_title: 'Old deleted case', case_status: 'NOT_RUN', expect: 'Gone', required: false, execution_mode: 'manual' },
]

/** TC-1 and TC-2 failed, both rerunnable one by one; TC-3 is a human check without a result. */
export const RERUN_ROWS = [{ case_id: 'TC-1', status: 'FAIL', actual: 'No notice', evidence: [] }, { case_id: 'TC-2', status: 'FAIL', actual: 'No alert', evidence: [] }]

/** A confirmation: the failing and blocked cases wait for a decision. */
export const confirmView = (fields: Record<string, unknown> = {}) => tsDocument({
  cases: REPORT_CASES,
  effective_result: { summary: { overall: 'FAIL', counts: counts(0, 1, 1, 1) }, cases: REPORT_ROWS },
  latest_result: runRow('tr_2', { overall: 'FAIL', summary: { counts: counts(0, 1, 1, 1) }, created_at: '2026-10-10T10:00:00Z', finished_at: '2026-10-10T10:02:00Z' }),
  last_execution: runRow('tr_2', { overall: 'FAIL', created_at: '2026-10-10T10:00:00Z' }),
  run_history: [runRow('tr_2', { overall: 'FAIL', created_at: '2026-10-10T10:00:00Z' }), runRow('tr_1')],
  ...fields,
})

/** A complete run that passed every case. */
export const completeView = () => tsDocument({
  cases: REPORT_CASES,
  effective_result: {
    summary: { overall: 'PASS', counts: counts(3, 0) },
    cases: [{ case_id: 'TC-1', status: 'PASS', actual: 'ok', evidence: [{ kind: 'log', value: 'ok.txt' }] }, { case_id: 'TC-2', status: 'PASS' }, { case_id: 'TC-3', status: 'PASS' }],
  },
})

/** Stale basis and no valid run: effective_result is the NOT_RUN mapping of the current cases (the server's map_results(cases, [])). */
export const staleView = (fields: Record<string, unknown> = {}) => {
  const cases = (fields.cases as typeof REPORT_CASES | undefined) ?? REPORT_CASES
  return tsDocument({
    cases, basis_valid: false, basis_verdict: { state: 'stale', reasons: ['source_changed'] },
    effective_result: { summary: { overall: 'NOT_RUN', counts: counts(0, 0, 0, cases.length) }, cases: cases.map((item) => ({ case_id: item.case_id, title: item.title, status: 'NOT_RUN' })) },
    latest_result: runRow('tr_2', { overall: 'FAIL', summary: { counts: counts(1, 1, 0, 1) }, created_at: '2026-10-10T10:00:00Z', finished_at: '2026-10-10T10:02:00Z', cases: STORED }),
    last_execution: runRow('tr_2', { overall: 'FAIL', created_at: '2026-10-10T10:00:00Z' }),
    run_history: [runRow('tr_2', { overall: 'FAIL', created_at: '2026-10-10T10:00:00Z' }), runRow('tr_1')],
    ...fields,
  })
}

/** TC-1 and TC-2 can be rerun one by one; TC-3 cannot. */
export const rerunView = () => tsDocument({
  cases: REPORT_CASES,
  case_capabilities: { 'TC-1': 'case_selectable', 'TC-2': 'case_selectable', 'TC-3': 'none' },
  effective_result: { summary: { overall: 'FAIL', counts: counts(0, 2, 0, 1) }, cases: RERUN_ROWS },
  latest_result: runRow('tr_2', { overall: 'FAIL', created_at: '2026-10-10T10:00:00Z' }),
  last_execution: runRow('tr_2', { overall: 'FAIL', created_at: '2026-10-10T10:00:00Z' }),
  run_history: [runRow('tr_2', { overall: 'FAIL', created_at: '2026-10-10T10:00:00Z' }), runRow('tr_1')],
})
