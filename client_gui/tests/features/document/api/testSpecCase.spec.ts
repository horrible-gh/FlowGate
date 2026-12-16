import { describe, expect, it } from 'vitest'
import {
  testSpecCasePayload,
  testSpecCaseRun,
  testSpecResultEnter,
  toTestSpecDocument,
  toTestSpecView,
} from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'

// The full-case read (every server case field, error detail and selected case ID in both read models), the single-case
// rerun route, and the manual result route, where a partial refusal is not a success.

const caseRow = {
  case_id: 'TC-1',
  title: 'Case',
  category: 'boundary',
  requirement: 'R1',
  execution_mode: 'automated',
  required: false,
  precondition: 'ready',
  input: 'hidden input',
  procedure: 'run',
  expected: 'ok',
  check_points: 'hidden checks',
  automation_ref: 'tests/test_x.py::test_x',
  test_assets: 'fixtures/input.json',
}

const response = {
  doc_id: 'ts',
  kind: 'TS',
  contract_version: 2,
  title: 'Keep title',
  cases: [caseRow],
  errors: [{ code: 'invalid_field', case_id: 'TC-1', field: 'input', message: 'Explain' }],
  active_run: { run_id: 'r', selected_case_ids: ['TC-1'] },
  effective_result: { cases: [{ case_id: 'TC-1', status: 'FAIL', actual: 'bad', evidence: [{ kind: 'log', value: 'log.txt' }] }] },
}

describe('full-case read', () => {
  it('normalizes every server case field, error detail and selected case ID in both read models', () => {
    const view = toTestSpecView(response)
    const doc = toTestSpecDocument(response)
    // The payload carries the written content (requirement + precondition) and check / checker instead of the raw fields.
    expect(testSpecCasePayload(doc.cases[0]!)).toEqual({
      case_id: 'TC-1',
      title: 'Case',
      content: 'R1\nready',
      procedure: 'run',
      expected: 'ok',
      check: 'code',
      checker: null,
      category: 'boundary',
      required: false,
      input: 'hidden input',
      check_points: 'hidden checks',
      automation_ref: 'tests/test_x.py::test_x',
      test_assets: 'fixtures/input.json',
    })
    expect(view.details?.cases).toEqual(doc.cases)
    expect(doc.errors).toEqual([{ code: 'invalid_field', caseId: 'TC-1', field: 'input', message: 'Explain' }])
    expect(view.activeRun?.selectedCaseIds).toEqual(['TC-1'])
    expect(view.details?.rows[0]).toMatchObject({ caseId: 'TC-1', status: 'FAIL', actual: 'bad', evidence: [{ kind: 'log', value: 'log.txt' }] })
  })
})

describe('single-case rerun and manual results', () => {
  it('single-case rerun calls the case route, separate from Graph/AI execution', async () => {
    const route = apiFake.on(
      'POST /api/v1/documents/:doc_id/test-spec/cases/:case_id/run',
      apiFake.ok({ run_id: 'case-run', status: 'running' }),
    )
    await expect(testSpecCaseRun('ts', 'TC/1')).resolves.toEqual({ runId: 'case-run', status: 'running' })
    expect(route.requests.map((request) => request.path)).toEqual(['/api/v1/documents/ts/test-spec/cases/TC%2F1/run'])
    expect(route.requests[0]!.body).toEqual({})
  })

  it('manual results and evidence use the existing result route; a partial refusal is not success', async () => {
    const result = { case_id: 'TC-1', status: 'PASS' as const, evidence: [{ kind: 'log', value: 'evidence', label: null }] }
    const route = apiFake.on(
      'POST /api/v1/documents/test-results',
      apiFake.ok({}),
      apiFake.ok({ refused_results: [{ case_id: 'TC-1', reason: 'server_owned' }] }),
    )
    await testSpecResultEnter('ts', result)
    expect(route.requests[0]!.path).toBe('/api/v1/documents/test-results')
    expect(route.requests[0]!.body).toEqual({ doc_id: 'ts', results: [result] })
    await expect(testSpecResultEnter('ts', result)).rejects.toMatchObject({ response: { status: 422 } })
  })
})
