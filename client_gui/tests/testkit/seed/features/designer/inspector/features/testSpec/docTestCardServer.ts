// A server for a test card (a TS with its report) on a Graph draft: the test view of the scenario with the cases it lists, the run
// start and cancel, the reads around them, and the card's document decisions.
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { decisionProviderServer } from '@testkit/seed/features/designer/inspector/parts/decisionProviders'
import type { DecisionServer } from '@testkit/seed/features/designer/inspector/parts/decisionServer'

export const docTestCardScenario = 'doc_instruction'
export const docTestCardReport = 'doc_report'

/** The test view of the scenario TS as the server answers it: the given cases, all automated and runnable, one finished run, none live. */
export function docTestCardView(caseIds: readonly string[]): Record<string, unknown> {
  return {
    doc_id: docTestCardScenario,
    kind: 'TS',
    contract_version: 2,
    title: 'Scenario',
    doc_review_status: null,
    tsr_doc_id: docTestCardReport,
    tsr_review_status: null,
    cases: caseIds.map((id) => ({ case_id: id, title: id, execution_mode: 'automated' })),
    case_capabilities: Object.fromEntries(caseIds.map((id) => [id, 'case_selectable'])),
    errors: [],
    run_available: true,
    active_run: null,
    run_history: [{ run_id: 'old-run', status: 'passed', created_at: '2026-11-04T10:00:00+09:00', finished_at: '2026-11-04T10:05:00+09:00' }],
  }
}

export interface DocTestCardServer {
  /** The card's document decisions. */
  decisions: DecisionServer
  /** The test view the server answers; change it between requests like the server would. */
  view: Record<string, unknown>
  /** The run starts and the run cancels received. */
  runStarts(): RecordedRequest[]
  runCancels(): RecordedRequest[]
}

/**
 * Answer a test card whose lines are the given slots and whose scenario lists the given cases. Starting a run makes `run-1` live,
 * cancelling it ends the run; every read the card makes besides these is not found.
 */
export function docTestCardServer(slots: readonly string[], caseIds: readonly string[]): DocTestCardServer {
  const decisions = decisionProviderServer(slots)
  const server: DocTestCardServer = {
    decisions,
    view: docTestCardView(caseIds),
    runStarts: () => starts.requests,
    runCancels: () => cancels.requests,
  }
  apiFake.on('GET /api/v1/documents/:doc/test-document', () => apiFake.ok(structuredClone(server.view)))
  apiFake.on('GET /api/v1/documents/:doc', (request) => {
    const docId = decodeURIComponent(request.path.split('/')[4] ?? '')
    return apiFake.ok({ doc_id: docId, project_id: 'p_provider', group_id: 'f_provider', type_code: 'TS', title: docId, status: 'open', doc_review_status: null, is_editable: true, group_disposed: false })
  })
  // the card's scenario on the scenario API: none (a card of the document era keeps its document's cases).
  apiFake.on('GET /api/v1/flows/:flow/nodes/:node/test-scenario', apiFake.ok({ ok: true, scenario: null }))
  apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false }))
  const starts = apiFake.on('POST /api/v1/documents/:doc/test-spec/runs', () => {
    server.view.active_run = { run_id: 'run-1', status: 'running', phase: 'executing', case_total: caseIds.length, selected_case_ids: [...caseIds], reported_case_ids: [] }
    return apiFake.ok({ run_id: 'run-1', status: 'running' })
  })
  const cancels = apiFake.on('POST /api/v1/documents/test-run/:run/cancel', () => {
    server.view.active_run = null
    return apiFake.ok({ run_id: 'run-1', status: 'cancelled' })
  })
  return server
}
