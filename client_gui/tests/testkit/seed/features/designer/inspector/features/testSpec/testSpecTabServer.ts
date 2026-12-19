// The test section (TestSpecTab in the Inspector) against its server: each TS has a state (its review, the TSR's review,
// the run history, the live run, the last run) and its test view is read from that state. A start, a cancel or an
// approval answers from the state; a test can refuse the next call of one kind, hold it until the test releases it,
// and switch the AI activity, the group's disposal and the permission answer. Other reads answer "not found".
import type { VueWrapper } from '@vue/test-utils'
import { expect } from 'vitest'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import type { FakeClock } from '@testkit/time/fakeClock'
import type { ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import {
  CASES, LEGACY_TS_DOC, TEST_FLOWS, TSR_DOC, TS_DOC, TS_NODE, counts, legacyDocument, liveRun, runRow, testSelection, tsDocument, tsrDocument,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'

export const FLOW = TEST_FLOWS.v01.flowId
export const OTHER_TS = 'doc_other_ts'

export interface TsState {
  review: string
  tsrReview: string
  history: Record<string, unknown>[]
  active: Record<string, unknown> | null
  last: Record<string, unknown> | null
}

export interface TestSpecTabServer {
  readonly states: Map<string, TsState>
  /** The permission answer, the AI run of the group, the group's disposal. */
  readonly flags: { allowed: boolean; running: boolean; disposed: boolean }
  state: (docId?: string) => TsState
  /** The next call of that name is this refusal (once). Names: read, start, approve, cancel; reads are `read:<doc>` when held. */
  refuse: (call: string, refusal: Reply) => void
  /** The next call of that name waits; the returned function releases it, and the answer is then computed. */
  hold: (call: string) => () => void
  /** The worker finishes the live run of a TS: `passed` / `failed` / `cancelled`. */
  finishLive: (docId: string, status: 'passed' | 'failed' | 'cancelled', overall?: string | null) => void
  /** The test view of a TS as the server answers it now. */
  view: (docId: string) => Record<string, unknown>
  /** The requests received with a method and a path part. */
  calls: (method: string, part: string) => RecordedRequest[]
}

const segment = (request: RecordedRequest, index: number): string => decodeURIComponent(request.path.split('/')[index] ?? '')
const locked = () => httpError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', message: 'm', run_live: true } })

const docRow = (docId: string, disposed: boolean) => ({
  doc_id: docId,
  group_id: FLOW,
  type_code: docId === TSR_DOC ? 'TSR' : 'TS',
  title: docId,
  status: 'open',
  doc_review_status: 'approved',
  group_disposed: disposed,
})

export function testSpecTabServer(): TestSpecTabServer {
  answerReadsNotFound()
  const states = new Map<string, TsState>([
    [TS_DOC, { review: 'approved', tsrReview: 'pending_review', history: [runRow('tr_0')], active: null, last: runRow('tr_0') }],
    [OTHER_TS, { review: 'approved', tsrReview: 'pending_review', history: [], active: null, last: null }],
  ])
  const flags = { allowed: true, running: false, disposed: false }
  let nextRun = 1
  const refusals = new Map<string, Reply>()
  const armed = new Set<string>()
  const releases = new Map<string, () => void>()

  const refusalOf = (call: string): Reply | null => {
    const refusal = refusals.get(call) ?? null
    refusals.delete(call)
    return refusal
  }
  /** Answer now, or hold the call until its release (the answer is computed at the release). */
  const gated = (call: string, compute: () => Reply): Reply => {
    if (!armed.delete(call)) return compute()
    const gate = deferred<Reply>()
    releases.set(call, () => gate.resolve(compute()))
    return { kind: 'hold', gate }
  }
  const stateOf = (docId: string): TsState => {
    const state = states.get(docId)
    if (!state) throw new Error(`no test state for ${docId}`)
    return state
  }
  const view = (docId: string): Record<string, unknown> => {
    if (docId === LEGACY_TS_DOC) return legacyDocument()
    const tsr = docId === TSR_DOC
    const state = stateOf(tsr ? TS_DOC : docId)
    const runFields = {
      run_history: state.active ? [state.active, ...state.history] : state.history,
      active_run: state.active,
      last_execution: state.active ?? state.last,
    }
    if (tsr) return tsrDocument({ ...runFields, report: state.history[0] ?? null, ts_review_status: state.review, doc_review_status: state.tsrReview })
    const latest = state.history[0] ?? null
    // The current case results belong to effective_result, not just the summary counts.
    const resultCounts = (latest?.summary as { counts?: ReturnType<typeof counts> } | null)?.counts
    const statuses = resultCounts ? [
      ...Array(resultCounts.pass).fill('PASS'), ...Array(resultCounts.fail).fill('FAIL'),
      ...Array(resultCounts.blocked).fill('BLOCKED'), ...Array(resultCounts.not_run).fill('NOT_RUN'),
    ] : []
    const resultCases = latest ? CASES.map((item, index) => ({
      ...item, status: statuses[index] ?? 'NOT_RUN',
    })) : []
    return tsDocument({
      doc_id: docId,
      ...runFields,
      latest_result: latest,
      effective_result: latest ? { summary: { overall: latest.overall, counts: (latest.summary as Record<string, unknown> | null)?.counts ?? null }, cases: resultCases } : null,
      doc_review_status: state.review,
      tsr_review_status: state.tsrReview,
    })
  }

  apiFake.on('GET /api/v1/documents/:doc/test-document', (request) => {
    const docId = segment(request, 4)
    return gated(`read:${docId}`, () => refusalOf('read') ?? apiFake.ok(view(docId)))
  })
  apiFake.on('GET /api/v1/documents/:doc', (request) => apiFake.ok(docRow(segment(request, 4), flags.disposed)))
  // the card's scenario on the scenario API: none (a card of the document era keeps its document's cases).
  apiFake.on('GET /api/v1/flows/:flow/nodes/:node/test-scenario', apiFake.ok({ ok: true, scenario: null }))
  apiFake.on('GET /api/v1/ai-invoke/active', (request) => {
    const groupId = request.query.group_id ?? null
    return apiFake.ok(flags.running ? { active: true, run_id: 'run_ai', status: 'running', group_id: groupId, mutation_locked: true } : { active: false, group_id: groupId })
  })
  apiFake.on('GET /api/v1/q/:doc', (request) => apiFake.ok({ ok: true, qa: { doc_id: segment(request, 4), status: null, items: [] } }))
  apiFake.on('POST /api/v1/documents/:doc/test-spec/runs', (request) => {
    const docId = segment(request, 4)
    return gated('start', () => {
      const state = stateOf(docId)
      const refusal = refusalOf('start')
        ?? (!flags.allowed ? httpError(403, { error: 'permission_denied' }) : null)
        ?? (flags.running ? locked() : null)
        ?? (flags.disposed ? httpError(409, { error: 'group_disposed', doc_id: docId }) : null)
        ?? (state.tsrReview === 'approved' ? httpError(409, { error: 'tsr_already_approved', doc_id: docId }) : null)
        ?? (state.active ? httpError(409, { error: 'run_in_progress', run_id: state.active.run_id }) : null)
      if (refusal) return refusal
      const runId = `tr_${nextRun++}`
      state.active = liveRun(runId, { phase: 'queued', reported_case_ids: [], created_at: '2026-10-09T11:00:00Z' })
      return apiFake.ok({ ok: true, run_id: runId, doc_id: docId, status: 'running', case_total: 2, selected_case_ids: ['TC-1', 'TC-2'] })
    })
  })
  apiFake.on('POST /api/v1/documents/:doc/review_transitions/approve', (request) => {
    const docId = segment(request, 4)
    return gated('approve', () => {
      const state = stateOf(docId)
      const refusal = refusalOf('approve')
        ?? (!['pending_review', 'revised'].includes(state.review) ? httpError(400, { detail: 'Invalid review transition' }) : null)
      if (refusal) return refusal
      state.review = 'approved'
      state.active = liveRun(`tr_${nextRun++}`, { phase: 'queued', reported_case_ids: [], created_at: '2026-10-09T11:00:00Z' })
      return apiFake.ok({ document: docRow(docId, flags.disposed), tr_commit: null })
    })
  })
  apiFake.on('POST /api/v1/documents/test-run/:run/cancel', (request) => {
    const runId = segment(request, 5)
    return gated('cancel', () => {
      const refusal = refusalOf('cancel') ?? (!flags.allowed ? httpError(403, { error: 'permission_denied' }) : null)
      if (refusal) return refusal
      const entry = [...states.values()].find((state) => state.active?.run_id === runId)
      if (!entry) return httpError(404, { error: 'run_not_found', run_id: runId })
      entry.active = { ...entry.active!, status: 'cancelling' }
      return apiFake.ok({ ok: true, run_id: runId, status: 'cancelling' })
    })
  })

  return {
    states,
    flags,
    state: (docId = TS_DOC) => stateOf(docId),
    refuse: (call, refusal) => { refusals.set(call, refusal) },
    hold: (call) => {
      armed.add(call)
      return () => releases.get(call)?.()
    },
    finishLive: (docId, status, overall = 'PASS') => {
      const state = stateOf(docId)
      const live = state.active!
      const done = { ...live, status, phase: 'finished', overall, summary: overall ? { counts: overall === 'FAIL' ? counts(1, 1, 0, 1) : counts(2, 0, 0, 1) } : null, created_at: '2026-10-09T12:00:00Z' }
      state.active = null
      state.last = done
      if (status !== 'cancelled') state.history = [done, ...state.history]
    },
    view,
    calls: (method, part) => apiFake.requests.filter((request) => request.method === method && request.path.includes(part)),
  }
}

// --- Page helpers ----------------------------------------------------------------------------------

export type Page = VueWrapper<any>

export const tabTarget = (flow: keyof typeof TEST_FLOWS = 'v01', node = TS_NODE): InspectorTarget => targetOf(testSelection(flow, node))
export const otherTsTarget = (): InspectorTarget => ({ ...tabTarget(), docId: OTHER_TS, nodeId: `doc:${OTHER_TS}` })

export const el = (w: Page, name: string) => w.find(`[data-test="${name}"]`)
export const isDisabled = (w: Page, name: string) => el(w, name).attributes('disabled') !== undefined
export const stateOfPage = (w: Page) => el(w, 'test-spec-state').attributes('data-state')
export const textOf = (w: Page, name: string) => el(w, name).text()

/** why ▶ / ■ cannot be used is the visible button's tooltip (no reason line under the report). */
export function reasonOf(w: Page): string | undefined {
  expect(el(w, 'test-spec-reason').exists()).toBe(false)
  return (el(w, 'test-spec-cancel').exists() ? el(w, 'test-spec-cancel') : el(w, 'test-spec-run')).attributes('title')
}

export async function click(w: Page, name: string): Promise<void> {
  await el(w, name).trigger('click')
  await settle(3)
}

export async function historyRuns(w: Page): Promise<(string | null)[]> {
  await click(w, 'test-card-run-history')
  return [...document.querySelectorAll('[data-test="test-spec-history-row"]')].map((row) => row.getAttribute('data-run'))
}

/** One server event on the project stream, then the coalesced refresh. */
export async function emitFrame(events: ProjectEventFrames, clock: FakeClock, type: string, docId: string | null, groupId: string | null = FLOW): Promise<void> {
  events.emit(type, { docId, groupId })
  await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
  await settle(3)
}
