// flowgate.v02.0048 T#11 — the test section's rules (D#1 §8, §10.1 테스트 column, §10.2 T#11 row). Pure
// functions over the target and the test view of its document (`GET /documents/{doc_id}/test-document`,
// normalized by `@/features/document`): which form the TS has, the Case tally, the run state, the run
// history rows and whether starting and cancelling a run are possible now.
//
// Form: a specification TS (contract 2) — or a TSR assembled from one — runs here: [▶ 실행] starts a server
// run of every automated Case, [■ 취소] cancels the live run. A legacy executable TS (contract 1) and any
// other answer keep their run in the v0.1 screen (↗ 열기); this section then shows no run operation.
//
// Operations (D#1 §8.3 rule 0): reading and ↗ 열기 are queries, always possible; starting and cancelling a
// run are changes. Starting is disabled with one reason, in the order of rule 6-1: ownership conflict,
// revision view, disposed group, AI running, then this feature's own — the server refused the user
// (403: admin or perm_test_run — the server owns permissions), an already approved report,
// no valid automated Case the server can
// run (read on a TS only: a TSR's view carries no Cases), a run in flight, a call in flight. Cancelling is offered while a run is live and is disabled by the
// read-only views, the permission refusal, a cancel already accepted and a call in flight; the server does
// not refuse a cancel for a disposed group or an AI run, so neither blocks reclaiming a runaway run.
// Not offered (D#1 §8.4, §10.2): a single Case's run, result entry, the Case editor (all in the document window), the
// Graph TS Node run (Graph execution integration) and the separate Case document kind.
import type { InspectorCardDocument, InspectorCardKind, InspectorReadOnly } from '../../inspectorTarget'

/** The parts of the target the section reads. */
export interface TestSpecTargetFacts {
  readonly docId: string | null
  readonly docType: string | null
  readonly cardKind: InspectorCardKind
  readonly cardDocuments?: readonly InspectorCardDocument[]
  readonly nodeType?: string | null
}

/** Document types the section is registered for (D#1 §5.3: V is left out by `docTypes`, not hidden here). */
export const TEST_SPEC_DOC_TYPES = ['TS', 'TSR'] as const

/** The document whose test view the section reads: the selected Node's own TS or TSR. */
export function testSpecTargetDocId(target: TestSpecTargetFacts | null): string | null {
  const scenario = target?.cardDocuments?.find((line) => line.slot === 'scenario')?.docId ?? null
  return target?.nodeType != null ? scenario ?? target.docId : target?.docId ?? scenario
}

/** The parts of a run record the rules read (the `@/features/document` TestSpecRun). */
export interface TestSpecRunFacts {
  readonly runId: string
  readonly status: string | null
  readonly phase: string | null
  readonly worktreeWait?: string | null
  readonly overall: string | null
  readonly runKind: string | null
  readonly caseTotal: number | null
  readonly passedCases?: number
  readonly selectedCases: number
  readonly reportedCases: number
  readonly counts: TestSpecCountsFacts | null
  readonly error: string | null
  readonly prepareRefused: string | null
  readonly startedAt: string | null
  readonly finishedAt: string | null
  readonly createdAt: string | null
  /** F172-30: the person who called the chat this run was made through. */
  readonly chatCaller?: { readonly name: string } | null
}

export interface TestSpecCountsFacts {
  readonly total: number
  readonly pass: number
  readonly fail: number
  readonly blocked: number
  readonly notRun: number
}

/** The parts of the test view the rules read (the `@/features/document` TestSpecView). */
export interface TestSpecViewFacts {
  readonly docId: string
  readonly kind: string
  readonly contractVersion: number | null
  readonly tsDocId: string | null
  readonly tsReviewStatus: string | null
  readonly tsrDocId: string | null
  readonly tsrReviewStatus: string | null
  readonly cases: readonly { readonly caseId: string; readonly executionMode: string | null; readonly required: boolean }[]
  readonly caseCapabilities: Readonly<Record<string, string>>
  /** F81: code case id -> the seconds its command may run. */
  readonly caseTimeouts?: Readonly<Record<string, number>>
  readonly specErrors: number
  readonly latest: TestSpecRunFacts | null
  readonly activeRun: TestSpecRunFacts | null
  readonly lastExecution: TestSpecRunFacts | null
  readonly history: readonly TestSpecRunFacts[]
  readonly effective: { readonly overall: string | null; readonly counts: TestSpecCountsFacts | null } | null
  readonly basisValid: boolean | null
  readonly basisState: string | null
  readonly gate: { readonly applies: boolean; readonly passed: boolean; readonly overall: string | null } | null
  /** F81: false = the server cannot run this TS now (no working folder); absent (an earlier server) = it can. */
  readonly runAvailable?: boolean
  /** F81: every run id of the TS, oldest first, read while `history` is full (`TEST_SPEC_HISTORY_CAP`). */
  readonly runOrder?: readonly string[] | null
}

/** spec = a specification TS (or its TSR) with a TS to run; legacy = an executable TS of the v0.1 runner. */
export type TestSpecForm = 'spec' | 'legacy' | 'none'

export function testSpecForm(view: TestSpecViewFacts | null): TestSpecForm {
  if (view === null) return 'none'
  if (view.contractVersion === 2 && view.tsDocId !== null && (view.kind === 'TS' || view.kind === 'TSR')) return 'spec'
  if (view.contractVersion === 1 && (view.kind === 'TS' || view.kind === 'TSR')) return 'legacy'
  return 'none'
}

/** Capabilities of a Case the server runner executes (`spec_execution_service.automated_selection`). */
const RUNNABLE_CAPABILITIES = new Set(['case_selectable', 'suite_only'])

export interface TestSpecTally {
  readonly total: number
  readonly required: number
  readonly automated: number
  readonly manual: number
  readonly external: number
  /** Automated Cases the server runner can execute (what [▶ 실행] runs). */
  readonly runnable: number
}

/** Case tally of a specification TS by execution mode (other modes count in `total` only). */
export function testSpecTally(view: TestSpecViewFacts | null): TestSpecTally {
  const cases = view?.cases ?? []
  const mode = (name: string) => cases.filter((item) => item.executionMode === name)
  return {
    total: cases.length,
    required: cases.filter((item) => item.required).length,
    automated: mode('automated').length,
    manual: mode('manual').length,
    external: mode('external').length,
    runnable: mode('automated').filter((item) => RUNNABLE_CAPABILITIES.has(view?.caseCapabilities[item.caseId] ?? '')).length,
  }
}

export type TestSpecRunStateKey =
  | 'queued'
  | 'preparing_worktree'
  | 'preparing'
  | 'executing'
  | 'finalizing'
  | 'cancelling'
  | 'prepare_failed'
  | 'execution_failed'
  | 'cancelled'
  | 'stale'
  | 'unchecked'
  | 'done'
  | 'none'

export type TestSpecTone = 'info' | 'success' | 'danger' | 'warning' | 'neutral'

export interface TestSpecRunState {
  readonly key: TestSpecRunStateKey
  /** A run is admitted or in flight. */
  readonly active: boolean
  readonly runId: string | null
  /** Cases the live run reported / selected. */
  readonly done: number
  readonly total: number
  /** Verdict of the valid result (done / stale / unchecked). */
  readonly overall: string | null
  /** Prepare refusal or execution error code of the newest run, when it produced no result. */
  readonly error: string | null
  readonly tone: TestSpecTone
}

const ACTIVE_PHASES = new Set(['queued', 'preparing_worktree', 'preparing', 'executing', 'finalizing'])
/** F81-32: a run the server gave up after failing to prepare the working folder: no result, cases stay waiting. */
export function testSpecWorktreeGaveUp(run: { readonly prepareRefused: string | null } | null | undefined): boolean {
  return !!run?.prepareRefused?.startsWith('worktree_prepare_failed')
}

const stamp = (run: TestSpecRunFacts | null): string => run?.createdAt ?? run?.startedAt ?? ''

const LIVE_STATUSES = new Set(['running', 'cancelling'])

/**
 * The run in flight: the view's live run, or else its newest server run while that is still running or
 * being cancelled and newer than the last result. The server reads the run list and the live run
 * separately, so one answer can carry a run that is just being cancelled in its history but not as the
 * live run; that run stays in flight here until the server's next event reads it again as finished.
 */
export function testSpecLiveRun(view: TestSpecViewFacts | null): TestSpecRunFacts | null {
  if (view === null) return null
  if (view.activeRun) return view.activeRun
  const last = view.lastExecution
  return last && LIVE_STATUSES.has(last.status ?? '') && stamp(last) >= stamp(view.latest) ? last : null
}

/**
 * The run state of a specification view — the same reading as the v0.1 screen's run pill
 * (`testSpecRun.ts specRunState`): a run in flight (`testSpecLiveRun`) by its phase; otherwise the newest server run when it
 * failed or was cancelled after the last result; otherwise the valid result (stale / unchecked / done).
 */
export function testSpecRunState(view: TestSpecViewFacts | null): TestSpecRunState {
  const base = { runId: null, done: 0, total: 0, overall: null, error: null }
  if (view === null || testSpecForm(view) !== 'spec') return { ...base, key: 'none', active: false, tone: 'neutral' }
  const live = testSpecLiveRun(view)
  if (live) {
    const phase = live.phase ?? 'queued'
    const key: TestSpecRunStateKey = live.status === 'cancelling' ? 'cancelling' : ACTIVE_PHASES.has(phase) ? (phase as TestSpecRunStateKey) : 'executing'
    return { ...base, key, active: true, runId: live.runId, done: live.reportedCases, total: live.selectedCases || live.caseTotal || 0, tone: 'info' }
  }
  const latest = view.latest
  const last = view.lastExecution
  // F81: a project that cannot run code (`run_available=false`) shows no "준비 실패": the line shows the result state
  // (실행 대기) instead. A run the server gave up preparing its working folder for (`worktree_prepare_failed`) is a
  // prepare failure like any other: it ends `failed` with no result, so the line says 준비 실패 and ▶ runs it again.
  const quietRefusal = !!last?.prepareRefused && view.runAvailable === false
  if (last && !quietRefusal && (last.status === 'failed' || last.status === 'cancelled') && stamp(last) >= stamp(latest)) {
    if (last.status === 'cancelled') return { ...base, key: 'cancelled', active: false, runId: last.runId, tone: 'warning' }
    return {
      ...base,
      key: last.prepareRefused ? 'prepare_failed' : 'execution_failed',
      active: false,
      runId: last.runId,
      error: last.prepareRefused ?? last.error,
      tone: 'danger',
    }
  }
  const overall = view.effective?.overall ?? latest?.overall ?? null
  if (!latest && !view.effective) return { ...base, key: 'none', active: false, tone: 'neutral' }
  if (view.basisValid === false) return { ...base, key: 'stale', active: false, overall, tone: 'warning' }
  if (view.basisState === 'unchecked') return { ...base, key: 'unchecked', active: false, overall, tone: 'neutral' }
  if (!latest) return { ...base, key: 'none', active: false, tone: 'neutral' }
  return { ...base, key: 'done', active: false, overall, tone: overall === 'PASS' ? 'success' : overall === 'FAIL' ? 'danger' : 'warning' }
}

/** Result counts shown: the valid result's, else the newest record's. */
export function testSpecCounts(view: TestSpecViewFacts | null): TestSpecCountsFacts | null {
  return view?.effective?.counts ?? view?.latest?.counts ?? null
}

/** Verdicts the server computes; anything else is shown as the raw value's own key `other`. */
const VERDICTS = new Set(['PASS', 'FAIL', 'BLOCKED', 'NOT_RUN'])

/** Message key (under `gui.inspector.testSpec.`) of a verdict. */
export function testSpecVerdictKey(overall: string | null): string {
  return overall && VERDICTS.has(overall) ? `verdict.${overall.toLowerCase()}` : 'verdict.other'
}

const RUN_STATUSES = new Set(['running', 'cancelling', 'passed', 'failed', 'cancelled'])

/** Message key of a run record's status. */
export function testSpecStatusKey(status: string | null): string {
  return status && RUN_STATUSES.has(status) ? `status.${status}` : 'status.other'
}

export interface TestSpecHistoryRow {
  readonly runId: string
  /**
   * F81: the run's fixed number — its place in creation order over every run of the TS, the oldest run #1 (never its
   * place in the list shown). null while it cannot be known (a full list without the full order): no number is guessed.
   */
  readonly number: number | null
  readonly statusKey: string
  readonly verdictKey: string | null
  readonly counts: TestSpecCountsFacts | null
  readonly at: string | null
  /** F172-30: the chat caller's name when the run was made through a chat ("채팅에서 (이름)"); null otherwise. */
  readonly chatBy: string | null
}

/** How many runs the test view's `run_history` keeps (the newest; `describe_test_document`). */
export const TEST_SPEC_HISTORY_CAP = 30

/**
 * F81: each run's number by creation order over every run of the TS (the oldest #1), so a new run does not renumber
 * the earlier ones. `order` is every run id of the TS, oldest first (the document read's uncut history): when it holds
 * every listed run, the numbers are its positions. Without it, a list shorter than the cap is already every run and is
 * numbered by its own creation order (runs without a time keep the server's order, newest first); a full list may have
 * lost its oldest runs, so it gets no numbers rather than shifted ones.
 */
export function testSpecRunNumbers(history: readonly { readonly runId: string; readonly createdAt?: string | null; readonly startedAt?: string | null }[], order?: readonly string[] | null): Map<string, number> {
  if (order) {
    const positions = new Map(order.map((runId, position) => [runId, position + 1]))
    if (history.every((run) => positions.has(run.runId))) return positions
  }
  if (history.length >= TEST_SPEC_HISTORY_CAP) return new Map()
  const ordered = history.map((run, index) => ({ run, index }))
    .sort((a, b) => {
      const at = a.run.createdAt ?? a.run.startedAt ?? '', bt = b.run.createdAt ?? b.run.startedAt ?? ''
      return at && bt && at !== bt ? (at < bt ? -1 : 1) : b.index - a.index
    })
  return new Map(ordered.map(({ run }, position) => [run.runId, position + 1]))
}

/** The newest runs first, at most `limit` (the server already keeps the newest 30); numbered over the whole list. */
export function testSpecHistory(view: TestSpecViewFacts | null, limit = 5): TestSpecHistoryRow[] {
  if (view === null || testSpecForm(view) !== 'spec') return []
  const numbers = testSpecRunNumbers(view.history, view.runOrder)
  return view.history.slice(0, limit).map((run) => ({
    runId: run.runId,
    number: numbers.get(run.runId) ?? null,
    statusKey: testSpecStatusKey(run.status),
    verdictKey: run.overall ? testSpecVerdictKey(run.overall) : null,
    counts: run.counts,
    at: run.finishedAt ?? run.startedAt ?? run.createdAt,
    chatBy: run.chatCaller?.name || null,
  }))
}

/** Execution-failure codes with their own sentence under `run_error.`; any other code gets the generic sentence with the code. */
const RUN_ERRORS = new Set(['group_worktree_unavailable'])
/**
 * Prepare-failure reason codes with their own sentence. Any other prepare code — `group_worktree_unavailable`,
 * `worktree_prepare_failed`, an unknown one — gets the one generic sentence, which does not show the code.
 */
const PREPARE_ERRORS = new Set(['build_timeout'])

export interface TestSpecRunError {
  /** Message key (under `gui.inspector.testSpec.`). */
  readonly key: string
  /** The server's raw code, kept for cause tracing (`data-code`); no sentence shows it. */
  readonly code: string
}

/**
 * The reason line of a run that failed to prepare or execute: the server's `prepare_refused` / `error` code, bare
 * (`group_worktree_unavailable`) or prefixed (`basis_capture_failed:group_worktree_unavailable`). Null otherwise.
 */
export function testSpecRunError(state: TestSpecRunState | null): TestSpecRunError | null {
  if (!state || (state.key !== 'prepare_failed' && state.key !== 'execution_failed')) return null
  const code = state.error?.trim() ?? ''
  if (!code) return null
  const tail = code.split(':').map((part) => part.trim()).filter(Boolean).pop() ?? ''
  if (state.key === 'prepare_failed') return { key: PREPARE_ERRORS.has(tail) ? `run_error.${tail}` : 'run_error.other', code }
  return { key: RUN_ERRORS.has(tail) ? `run_error.${tail}` : 'run_error.execution_other', code }
}

export type TestSpecOperation = 'read' | 'open' | 'run' | 'cancel'

/** Reading and opening are queries; starting and cancelling a run change the server state (D#1 §8.3 rule 0). */
export const TEST_SPEC_OPERATION_CLASS: Readonly<Record<TestSpecOperation, 'change' | 'query'>> = {
  read: 'query',
  open: 'query',
  run: 'change',
  cancel: 'change',
}

export interface TestSpecInput {
  readonly readOnly: InspectorReadOnly
  readonly groupDisposed: boolean
  readonly aiRunning: boolean
  readonly writing?: boolean
  /** The test view of the target document, null before it is read. */
  readonly view: TestSpecViewFacts | null
  /** The server refused this user a run call on this document (403). */
  readonly denied: boolean
  /** A start or cancel is waiting for the server or for the read after it. */
  readonly busy: boolean
}

export interface TestSpecAvailabilityItem {
  readonly visible: boolean
  readonly enabled: boolean
  /** Message key (under `gui.inspector.testSpec.`) of why it is disabled, or null. */
  readonly reason: string | null
}

export type TestSpecAvailability = Readonly<Record<TestSpecOperation, TestSpecAvailabilityItem>>

/** Why starting a run is disabled: one reason, in the order of D#1 §8.3 rule 6-1. */
export function testSpecRunDisabledReason(input: TestSpecInput): string | null {
  if (input.readOnly === 'archived') return 'reason.read_only_archived'
  if (input.readOnly === 'conflict') return 'reason.read_only_conflict'
  if (input.readOnly === 'revision') return 'reason.read_only_revision'
  if (input.groupDisposed) return 'reason.disposed'
  if (input.writing) return 'guard.writing'
  if (input.aiRunning) return 'reason.ai_running'
  if (input.denied) return 'reason.forbidden'
  const view = input.view
  if (view === null) return 'reason.busy'
  // F81: only a project without Git integration cannot run (`run_available=false`; ▶ is not drawn). A missing working
  // folder is prepared by the server after ▶.
  if (view.runAvailable === false) return 'reason.git_disabled'
  if (view.tsrReviewStatus === 'approved') return 'reason.report_approved'
  // Only a TS view carries its Cases; a TSR's run is judged by the server (422 no_automated_bindings).
  if (view.kind === 'TS') {
    if (view.specErrors > 0) return 'reason.invalid_spec'
    if (testSpecTally(view).runnable === 0) {
      const automated = view.cases.filter(c => c.executionMode === 'automated')
      if (!automated.length) return 'reason.no_automated'
      const capabilities = automated.map(c => view.caseCapabilities[c.caseId])
      return capabilities.includes('command_invalid') ? 'reason.command_invalid'
        : capabilities.includes('command_missing') ? 'reason.command_missing' : 'reason.automation_unbound'
    }
  }
  if (testSpecLiveRun(view)) return 'reason.run_active'
  if (input.busy) return 'reason.busy'
  return null
}

/** Why cancelling the live run is disabled (read-only views, the permission refusal, an accepted cancel, a call in flight). */
export function testSpecCancelDisabledReason(input: TestSpecInput): string | null {
  if (input.readOnly === 'archived') return 'reason.read_only_archived'
  if (input.readOnly === 'conflict') return 'reason.read_only_conflict'
  if (input.readOnly === 'revision') return 'reason.read_only_revision'
  if (input.denied) return 'reason.forbidden'
  if (testSpecLiveRun(input.view)?.status === 'cancelling') return 'reason.cancelling'
  if (input.busy) return 'reason.busy'
  return null
}

/**
 * Reading and ↗ 열기 are always possible. On a specification view, [▶ 실행] shows while no run is live and
 * [■ 취소] while one is; each is disabled with the first reason that holds. A legacy or unknown view shows
 * neither (its run is in the v0.1 screen). Every ownership (a document feature, D#1 §8.3 rules 2-4).
 */
export function testSpecAvailability(input: TestSpecInput): TestSpecAvailability {
  const spec = testSpecForm(input.view) === 'spec'
  const live = spec && testSpecLiveRun(input.view) !== null
  const hidden: TestSpecAvailabilityItem = { visible: false, enabled: false, reason: null }
  const item = (visible: boolean, reason: string | null): TestSpecAvailabilityItem =>
    visible ? { visible: true, enabled: reason === null, reason } : hidden
  return {
    read: { visible: true, enabled: true, reason: null },
    open: { visible: true, enabled: true, reason: null },
    run: item(spec && !live, testSpecRunDisabledReason(input)),
    cancel: item(live, testSpecCancelDisabledReason(input)),
  }
}

/** Kinds of a refused call or a failed read (the `@/features/document` testSpecErrorOf kinds). */
export type TestSpecFailureKind =
  | 'forbidden'
  | 'running'
  | 'disposed'
  | 'not_approved'
  | 'report_approved'
  | 'origin_pending'
  | 'no_automated'
  | 'conflict'
  | 'invalid'
  | 'not_found'
  | 'network'
  | 'other'

/** Message key of a refused start / cancel; the view is read again after every call. */
export function testSpecFailureKey(operation: 'run' | 'cancel', kind: TestSpecFailureKind): string {
  if (kind === 'other' || kind === 'invalid' || kind === 'conflict') return `failure.${operation}_${kind}`
  return `failure.${kind}`
}

/** A refusal that keeps the run operations disabled for this document: the server's permission answer. */
export function testSpecDeniedBy(kind: TestSpecFailureKind): boolean {
  return kind === 'forbidden'
}

/** Message key of a failed read of the test view. */
export function testSpecErrorKey(kind: TestSpecFailureKind): string {
  return kind === 'forbidden' || kind === 'not_found' || kind === 'network' ? `error.${kind}` : 'error.other'
}

// --- flowgate.v02.0051 stage 2 — the v7 테스트 card lines ---
// flowgate.v02.0053 T#5 (0053 CH) — instruction · 시나리오 · report (cases → 시나리오, 결과 → report, no type code in a
// name). The lines are the card's documents the server made when it was placed (T#1: instruction TS, 시나리오 the
// same TS — the cases live in it, contract 2 — and report TSR), so a test card without a bound document still
// shows and opens them. Without card lines (a TS / TSR document Node) the test view and the bound document
// fill them as before. The instruction line is hidden when the card's settings omit the instruction (v7).

export type TestSpecSlotTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'running' | 'hold'

export interface TestSpecSlotState {
  /** `review_status.*` / `slot_state.*` are the Frame's wordings; `state.*` this feature's run states. */
  readonly key: string
  readonly raw: string
  readonly tone: TestSpecSlotTone
}

export interface TestSpecSlot {
  readonly key: 'scenario' | 'report'
  readonly kind: 'document'
  readonly id: string | null
  readonly empty: boolean
  /** Message key (under `gui.inspector.testSpec.`) of why the line has no document, or null. */
  readonly emptyKey: string | null
  readonly state: TestSpecSlotState | null
  /** Which summary the line shows: the case tally, the result counts, or the run progress. */
  readonly summary: 'tally' | 'counts' | 'progress' | null
  readonly progress: number | null
  readonly focus: boolean
  readonly open: 'enabled' | 'none'
}

/** The parts of the target the lines read. */
export interface TestSpecLineFacts extends TestSpecTargetFacts {
  readonly docReviewStatus: string | null
  readonly docStatus: string | null
  readonly cardDocuments: readonly InspectorCardDocument[]
}

const REVIEW_TONES: Readonly<Record<string, TestSpecSlotTone>> = {
  pending_review: 'warning',
  approved: 'success',
  rejected: 'danger',
  revised: 'info',
}

function reviewState(status: string | null): TestSpecSlotState | null {
  const review = status?.trim() ?? ''
  return review ? { key: `review_status.${review}`, raw: review, tone: REVIEW_TONES[review] ?? 'neutral' } : null
}

/** The state of a document: its review status, else its document status (draft / open / closed). */
export function testSpecDocumentState(reviewStatus: string | null, docStatus: string | null): TestSpecSlotState | null {
  const review = reviewState(reviewStatus)
  if (review) return review
  const status = docStatus?.trim() ?? ''
  if (!status) return null
  if (status === 'closed') return { key: 'slot_state.closed', raw: status, tone: 'neutral' }
  // a document being written asks nothing of the operator — a neutral state draws no badge.
  return { key: 'slot_state.writing', raw: status, tone: 'neutral' }
}

const RUN_TONES: Readonly<Record<TestSpecTone, TestSpecSlotTone>> = { info: 'running', success: 'success', danger: 'danger', warning: 'warning', neutral: 'neutral' }

const waiting = (state: TestSpecSlotState | null) => state?.raw === 'pending_review' || state?.raw === 'rejected'

function emptyLine(key: TestSpecSlot['key'], emptyKey: string | null): TestSpecSlot {
  return { key, kind: 'document', id: null, empty: true, emptyKey, state: null, summary: null, progress: null, focus: false, open: 'none' }
}

/**
 * F81-9: the two lines (시나리오 · 레포트) from the card's documents, the test view and the target — a test card has
 * no instruction line, even when the server still sends one (its TS document is the 시나리오). A document's state is the
 * test view's review status when the view read that document, else the card line's (or the bound document's) state;
 * the report line shows a live or finished run's state and progress first.
 */
export function testSpecSlots(view: TestSpecViewFacts | null, target: TestSpecLineFacts): readonly TestSpecSlot[] {
  const type = target.docType?.trim().toUpperCase() ?? ''
  const own = (slot: string) => target.cardDocuments.find((line) => line.slot === slot) ?? null
  const bound = (kind: string) => (target.docId !== null && type === kind ? target.docId : null)
  const viewTs = view ? (view.kind === 'TS' ? view.docId : view.tsDocId) : null
  const viewTsr = view ? (view.kind === 'TSR' ? view.docId : view.tsrDocId) : null

  const stateOf = (id: string, slot: string, viewId: string | null, viewReview: string | null) => {
    const fromView = view && id === viewId ? reviewState(viewReview) : null
    if (fromView) return fromView
    const line = own(slot)
    if (line?.docId === id) return testSpecDocumentState(line.docReviewStatus, line.status)
    return id === target.docId ? testSpecDocumentState(target.docReviewStatus, target.docStatus) : null
  }

  // The TS document: the 시나리오 line's, else the one an instruction line still carries (server data only), else the view's.
  const ownScenario = own('scenario') ?? own('instruction')
  const scenarioId = ownScenario ? ownScenario.docId : (viewTs ?? bound('TS'))
  const scenario: TestSpecSlot = scenarioId
    ? {
        key: 'scenario',
        kind: 'document',
        id: scenarioId,
        empty: false,
        emptyKey: null,
        state: stateOf(scenarioId, ownScenario?.slot ?? 'scenario', viewTs, view?.tsReviewStatus ?? null),
        summary: testSpecForm(view) === 'spec' && scenarioId === viewTs ? 'tally' : null,
        progress: null,
        focus: false,
        open: 'enabled',
      }
    : emptyLine('scenario', 'empty.after_run')

  const run = testSpecRunState(view)
  const live = run.active && !!run.total
  const ownReport = own('report')
  const tsrId = ownReport ? ownReport.docId : (viewTsr ?? bound('TSR'))
  const reportState: TestSpecSlotState | null =
    view && run.key !== 'none'
      ? { key: `state.${run.key}`, raw: run.key, tone: RUN_TONES[run.tone] }
      : tsrId
        ? stateOf(tsrId, 'report', viewTsr, view?.tsrReviewStatus ?? null)
        : null
  const hasReport = tsrId !== null || (view !== null && run.key !== 'none')
  const report: TestSpecSlot = hasReport
    ? {
        key: 'report',
        kind: 'document',
        id: tsrId,
        empty: false,
        emptyKey: null,
        state: reportState,
        summary: live ? 'progress' : testSpecCounts(view) ? 'counts' : null,
        progress: live ? Math.round((run.done / run.total) * 100) : null,
        focus: run.overall === 'fail' || waiting(reportState),
        open: tsrId ? 'enabled' : 'none',
      }
    : emptyLine('report', 'empty.after_run')

  return [scenario, report]
}


// v8 card presentation: keep the 0048 result validity rules, with a single-case retry overlay.
export type TestCardWriting = 'initial' | 'rewrite-all' | 'rewrite-case' | null
export type TestCardStage = 1 | 2 | 3 | 4 | 5 | 6
export interface TestCardPresentation {
  readonly stage: TestCardStage
  readonly stateKey: string
  readonly tone: TestSpecSlotTone
  readonly pending: number
  readonly runScope: 'all' | 'case' | null
  readonly retryCaseId: string | null
  readonly resultState: TestSpecRunState
  readonly hasScenario: boolean
  readonly hasReport: boolean
  readonly canFollow: boolean
}

export function testCardPresentation(
  view: TestSpecViewFacts | null,
  writing: TestCardWriting = null,
  rows: readonly { readonly caseId: string; readonly status: string | null }[] = [],
): TestCardPresentation {
  const hasScenario = !!view?.cases.length
  const runnable = view?.cases.filter((c) => c.executionMode === 'automated' && RUNNABLE_CAPABILITIES.has(view.caseCapabilities[c.caseId])) ?? []
  const attempt = testSpecLiveRun(view) ?? view?.lastExecution ?? null
  const ids = (attempt as (TestSpecRunFacts & { selectedCaseIds?: readonly string[] }) | null)?.selectedCaseIds ?? []
  const retry = ids.length === 1 && runnable.length > 1
  const retryCaseId = retry ? ids[0] : null
  // A retry does not replace the valid aggregate until it supplies a result. Staleness still wins.
  const base = retry && view && (!view.latest || stamp(attempt) >= stamp(view.latest))
    ? testSpecRunState({ ...view, activeRun: null, lastExecution: null })
    : testSpecRunState(view)
  const live = testSpecLiveRun(view)
  const resultState = retry ? base : testSpecRunState(view)
  const counts = testSpecCounts(view)
  const failed = rows.filter((r) => r.status === 'FAIL' || r.status === 'BLOCKED').length
  const manual = view?.cases.filter((c) => !rows.some((r) => r.caseId === c.caseId && ['PASS', 'FAIL', 'BLOCKED'].includes(r.status ?? ''))).length ?? 0
  const pending = Math.max(failed, (counts?.fail ?? 0) + (counts?.blocked ?? 0)) + manual
  let stage: TestCardStage
  if (!hasScenario) stage = writing === 'initial' ? 2 : 1
  else if (live && !retry) stage = 4
  else if (!['done', 'unchecked'].includes(resultState.key)) stage = 3
  else stage = pending ? 5 : 6
  const hasReport = !!view && (!!live || !!view.latest || !!view.effective)
  const stateKey = stage === 1 ? 'stage.waiting' : stage === 2 ? 'stage.writing'
    : stage === 4 ? (live?.status === 'cancelling' ? 'state.cancelling' : live?.phase === 'preparing_worktree' ? 'run_preparing' : 'stage.running')
    : stage === 5 ? 'stage.confirm' : stage === 6 ? 'stage.complete'
    : resultState.key === 'none' ? 'stage.ready' : `state.${resultState.key}`
  return { stage, stateKey, tone: stage === 2 || stage === 4 ? 'info' : stage === 5 ? 'warning' : stage === 6 ? 'success' : resultState.tone,
    pending, runScope: live ? (retry ? 'case' : 'all') : null, retryCaseId, resultState,
    hasScenario, hasReport, canFollow: stage === 6 && !live && ['done', 'unchecked'].includes(resultState.key) }
}
