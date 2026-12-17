// the test section's state (the earlier implementation row). The test view of
// the selected TS / TSR (runs, live run, Case tally, result summary) is read through useInspectorResource
// and read again on the server's test run events — started, phase, Case / stage finished, finished — of
// the TS the runs belong to (a TSR's runs are its TS's: the frames carry the TS doc_id), on a review state
// change of either document and on a reconnect. Starting and cancelling call the existing v0.1 API, then
// read the view and the guard again — success or refusal (D#1 §7.3, §8.1). Whether they are possible also
// reads the Flow's AI activity and the group's disposal (`group_disposed` of the document read). There is
// no permission list on the client (D#1 §8.2): a 403 of the server disables both with its reason for this
// document until another document is selected. ↗ Open opens the document in its window (openDocument).
import { computed, ref, watch, type ComputedRef, type Ref } from 'vue'
import {
  reviewActivityRead,
  reviewDocumentRead,
  testSpecErrorOf,
  testSpecRead,
  testSpecCaseRun,
  testSpecResultEnter,
  type TestSpecResultEntry,
  testSpecRunCancel,
  testSpecRunStart,
  testSpecRunOrderRead,
  type TestSpecView,
} from '@/features/document'
import { cardDocumentContext, openDocument } from '../../openDocument'
import type { InspectorFlowWritable } from '../../inspectorHost'
import { inspectorCardWorkReadOnly, type InspectorTarget } from '../../inspectorTarget'
import {
  useInspectorResource,
  type InspectorEventMatch,
  type InspectorEventScope,
  type InspectorResource,
  type InspectorResourceStatus,
} from '../../useInspectorResource'
import {
  testSpecAvailability,
  testSpecCounts,
  testSpecDeniedBy,
  testSpecErrorKey,
  testSpecFailureKey,
  testSpecForm,
  testSpecHistory,
  testSpecLiveRun,
  testSpecRunState,
  testSpecRunDisabledReason,
  testSpecTally,
  testSpecTargetDocId,
  TEST_SPEC_HISTORY_CAP,
  type TestSpecAvailability,
  type TestSpecCountsFacts,
  type TestSpecForm,
  type TestSpecHistoryRow,
  type TestSpecRunState,
  type TestSpecTally,
} from './testSpecModel'

/** Server events after which the test view is read again (`services/test_run_service.py`, review state). */
export const TEST_SPEC_EVENTS = [
  'test_run_started',
  'test_run_phase',
  'test_case_finished',
  'test_stage_finished',
  'test_run_finished',
  'doc_review_status_changed',
  'document_explorer_refresh',
  'group_view_refresh',
] as const

/** Server events after which the change guard (AI activity, disposal) is read again. */
export const TEST_SPEC_GUARD_EVENTS = ['ai_invoke_started', 'ai_invoke_finished', 'document_explorer_refresh'] as const

/**
 * A frame about the view: the target document, the TS its runs belong to or the report the TS feeds
 * (known once the view is read), or a Flow-level frame (no doc_id) of the target Flow.
 */
export function testSpecEventMatches(view: () => Pick<TestSpecView, 'docId' | 'tsDocId' | 'tsrDocId'> | null): InspectorEventMatch {
  return (frame, scope) => {
    if (frame.docId === null) return frame.groupId === scope.flowId
    if (scope.docId !== null && frame.docId === scope.docId) return true
    const read = view()
    return !!read && read.docId === scope.docId && (frame.docId === read.tsDocId || frame.docId === read.tsrDocId)
  }
}

/** A guard event of any document of the target Flow, or of the target document itself. */
export const testSpecGuardMatches: InspectorEventMatch = (frame, scope) =>
  frame.groupId === scope.flowId || (scope.docId !== null && frame.docId === scope.docId)

function scopeOf(target: InspectorTarget | null): InspectorEventScope | null {
  return target ? { projectId: target.projectId, flowId: target.flowId, docId: testSpecTargetDocId(target) } : null
}

export interface TestSpecGuard {
  readonly aiRunning: boolean
  readonly groupDisposed: boolean
  readonly writingDocument: string | null
  readonly editable: boolean | null
}

export interface TestSpecFailure {
  readonly operation: 'run' | 'cancel' | 'rerunCase' | 'resultEntry'
  readonly key: string
}

export interface TestSpecState {
  /** The test view of the target document, or null before it is read. */
  readonly view: ComputedRef<TestSpecView | null>
  readonly form: ComputedRef<TestSpecForm>
  readonly tally: ComputedRef<TestSpecTally>
  readonly runState: ComputedRef<TestSpecRunState>
  readonly counts: ComputedRef<TestSpecCountsFacts | null>
  readonly history: ComputedRef<readonly TestSpecHistoryRow[]>
  readonly availability: ComputedRef<TestSpecAvailability>
  readonly runDisabledReason: ComputedRef<string | null>
  readonly caseDisabledReason: ComputedRef<string | null>
  readonly resultDisabledReason: ComputedRef<string | null>
  readonly status: Readonly<Ref<InspectorResourceStatus>>
  readonly stale: Readonly<Ref<boolean>>
  /** Message key of the failed read, or null. */
  readonly errorKey: ComputedRef<string | null>
  /** The start / cancel waiting for the server or for the read after it, or null. */
  readonly busy: Readonly<Ref<'run' | 'cancel' | 'rerunCase' | 'resultEntry' | null>>
  /** The last refused start / cancel on this document, or null. */
  readonly failure: Readonly<Ref<TestSpecFailure | null>>
  /** Starts a run of every automated Case of the TS; nothing is sent when starting is disabled. */
  readonly guard: ComputedRef<TestSpecGuard | null>
  rerunCase(caseId: string): Promise<boolean>
  enterResult(result: TestSpecResultEntry): Promise<boolean>
  run(): Promise<boolean>
  /** Cancels the live run; nothing is sent when cancelling is disabled. */
  cancel(): Promise<boolean>
  /** Opens a document (the target, its TS or its report) in its document window. */
  open(docId: string): void
  reload(): Promise<void>
}

/** `writable`: the host's archive check a call waits for before it is sent (none = it is sent). */
export function useTestSpec(target: () => InspectorTarget | null, writing: () => boolean = () => false, writable?: InspectorFlowWritable): TestSpecState {
  const scope = () => scopeOf(target())
  const docId = () => scope()?.docId ?? null
  // The matcher reads the view this resource holds, so a TSR also hears its TS's run frames.
  let resource: InspectorResource<TestSpecView> | null = null
  const resourceView = () => resource?.data.value ?? null
  // the run numbers count every run of the TS. The test view keeps the newest 30 only, so once its list is full the
  // whole order is read from the TS's document; it is kept while it still holds every listed run (a new run reads it again).
  let runOrder: { readonly tsDocId: string; readonly ids: readonly string[] } | null = null
  async function withRunOrder(view: TestSpecView): Promise<TestSpecView> {
    const tsDocId = view.tsDocId
    if (!tsDocId || view.history.length < TEST_SPEC_HISTORY_CAP) return view
    const kept = runOrder
    if (kept && kept.tsDocId === tsDocId && view.history.every((run) => kept.ids.includes(run.runId))) return { ...view, runOrder: kept.ids }
    try {
      const ids = await testSpecRunOrderRead(tsDocId)
      runOrder = { tsDocId, ids }
      return { ...view, runOrder: ids }
    } catch {
      // The numbers stay unknown (none is guessed); the rest of the view is shown as read.
      return { ...view, runOrder: null }
    }
  }
  resource = useInspectorResource<TestSpecView>({
    target: scope,
    read: async (id) => {
      const view = await testSpecRead(id)
      if (view.kind !== 'TSR' || !view.tsDocId) return withRunOrder(view)
      const ts = await testSpecRead(view.tsDocId)
      // the TS's run judgment counts too (either answer saying "cannot run" turns ▶ off).
      return withRunOrder({ ...view, cases: ts.cases, caseCapabilities: ts.caseCapabilities, caseTimeouts: ts.caseTimeouts,
        runAvailable: view.runAvailable !== false && ts.runAvailable !== false, runBlockReason: view.runBlockReason ?? ts.runBlockReason ?? null,
        details: ts.details ? { ...ts.details, rows: view.details?.rows ?? [], storedRows: view.details?.storedRows ?? [] } : view.details })
    },
    events: TEST_SPEC_EVENTS,
    matches: testSpecEventMatches(resourceView),
  })
  const read = resource
  const guard = useInspectorResource<TestSpecGuard>({
    target: scope,
    read: async (id) => {
      const flowId = target()?.flowId
      if (!flowId) throw new Error('no target Flow')
      const [activity, document] = await Promise.all([reviewActivityRead(flowId), reviewDocumentRead(id)])
      const currentView = resourceView()
      const tsId = currentView?.docId === id ? currentView.tsDocId : null
      const specification = tsId && tsId !== id ? await reviewDocumentRead(tsId) : document
      // The lock is the server's write lease (`mutation_locked`), not `active`: a chat answer holds no lease and the
      // server takes a case run, a result or a save meanwhile, so it locks nothing here (writingDocument still reads `active`).
      return { aiRunning: activity.mutationLocked, groupDisposed: document.groupDisposed, writingDocument: activity.active && ['new', 'edit', 'rework'].includes(activity.actionScope ?? '') ? activity.docRef : null, editable: specification.record.isEditable ?? null }
    },
    events: TEST_SPEC_GUARD_EVENTS,
    matches: testSpecGuardMatches,
  })

  const busy = ref<'run' | 'cancel' | 'rerunCase' | 'resultEntry' | null>(null)
  const failure = ref<TestSpecFailure | null>(null)
  const denied = ref(false)

  // A refusal and what it blocks belong to the document they were refused on.
  watch(docId, () => {
    failure.value = null
    denied.value = false
  })

  const view = computed(() => {
    const data = read.data.value
    const current = docId()
    return data && current && data.docId === current ? data : null
  })

  // A TSR document node keeps reading its own view, while TS edits use the TS permission facts.
  watch(() => view.value?.tsDocId ?? null, (id) => { if (id && id !== docId()) void guard.reload() })

  const availabilityInput = () => ({
      // the test card's view lock (testCardReadOnly in testCardSession.ts)
      readOnly: inspectorCardWorkReadOnly(target()),
      // An unanswered guard read does not block: the server refuses on the same facts.
      groupDisposed: guard.data.value?.groupDisposed === true,
      aiRunning: guard.data.value?.aiRunning === true,
      writing: writing(),
      view: view.value,
      denied: denied.value,
      busy: busy.value !== null,
    })
  const availability = computed(() => testSpecAvailability(availabilityInput()))
  const runDisabledReason = computed(() => testSpecRunDisabledReason(availabilityInput()))

  const errorKey = computed(() => (read.status.value === 'error' ? testSpecErrorKey(testSpecErrorOf(read.error.value).kind) : null))

  /** Runs one call; success or refusal, the view and the guard are read again before it ends. */
  async function change(operation: 'run' | 'cancel' | 'rerunCase' | 'resultEntry', call: () => Promise<unknown>): Promise<boolean> {
    const id = docId()
    if (id === null) return false
    busy.value = operation
    failure.value = null
    let ok = false
    try {
      // Not sent unless the Flow's archive answer is "open" (waited for while it is read again).
      const flowId = target()?.flowId
      const allowed = !writable || (!!flowId && writable(flowId))
      if (allowed !== true && (!(await allowed) || docId() !== id)) return false
      try {
        await call()
        ok = true
      } catch (error) {
        if (docId() === id) {
          const kind = testSpecErrorOf(error).kind
          failure.value = { operation, key: testSpecFailureKey(operation === 'cancel' ? 'cancel' : 'run', kind) }
          if (testSpecDeniedBy(kind)) denied.value = true
        }
      }
      // The buttons stay closed until the read is back, so the old view cannot send the same call twice.
      if (docId() === id) await Promise.all([read.reload(), guard.reload()])
    } finally {
      busy.value = null
    }
    return ok
  }

  async function run(): Promise<boolean> {
    const tsDocId = view.value?.tsDocId ?? null
    if (tsDocId === null || !availability.value.run.visible || !availability.value.run.enabled) return false
    return change('run', () => testSpecRunStart(tsDocId))
  }

  async function cancel(): Promise<boolean> {
    const runId = testSpecLiveRun(view.value)?.runId ?? null
    if (runId === null || !availability.value.cancel.visible || !availability.value.cancel.enabled) return false
    return change('cancel', () => testSpecRunCancel(runId))
  }

  function testSpecRunDisabledReasonForCase(operation: 'rerunCase' | 'resultEntry' = 'rerunCase'): string | null {
    const input = { readOnly: inspectorCardWorkReadOnly(target()), groupDisposed: guard.data.value?.groupDisposed === true,
      aiRunning: guard.data.value?.aiRunning === true, writing: writing(), denied: denied.value, busy: busy.value !== null,
      // an approved report locks no case. A case's run, result and evidence stay possible; the
      // server sends the report approval back to working when the change alters its tally.
      view: view.value ? { ...view.value, kind: 'TSR', tsrReviewStatus: null,
        // Recording a result does not execute a command or require a working folder.
        runAvailable: operation === 'resultEntry' ? true : view.value.runAvailable } : null }
    return testSpecRunDisabledReason(input)
  }

  return {
    view,
    guard: computed(() => guard.data.value),
    rerunCase: async (caseId) => {
      const viewNow = view.value
      if (!viewNow?.tsDocId || testSpecRunDisabledReasonForCase()) return false
      if (viewNow.caseCapabilities[caseId] !== 'case_selectable' || !viewNow.cases.some((c) => c.caseId === caseId && c.executionMode === 'automated')) return false
      return change('rerunCase', () => testSpecCaseRun(viewNow.tsDocId!, caseId))
    },
    enterResult: async (result) => {
      const viewNow = view.value
      if (!viewNow?.tsDocId || testSpecRunDisabledReasonForCase('resultEntry')) return false
      const item = viewNow.cases.find((c) => c.caseId === result.case_id)
      if (!item) return false
      return change('resultEntry', () => testSpecResultEnter(viewNow.tsDocId!, result))
    },
    form: computed(() => testSpecForm(view.value)),
    tally: computed(() => testSpecTally(view.value)),
    runState: computed(() => testSpecRunState(view.value)),
    counts: computed(() => testSpecCounts(view.value)),
    history: computed(() => testSpecHistory(view.value)),
    availability,
    runDisabledReason,
    caseDisabledReason: computed(() => testSpecRunDisabledReasonForCase()),
    resultDisabledReason: computed(() => testSpecRunDisabledReasonForCase('resultEntry')),
    status: read.status,
    stale: read.stale,
    errorKey,
    busy,
    failure,
    run,
    cancel,
    open: (id) => openDocument(id, 'view', { card: cardDocumentContext(target(), id) }),
    reload: async () => {
      await Promise.all([read.reload(), guard.reload()])
    },
  }
}
