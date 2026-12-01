// the state and the calls of one work plan edit window: the read (`GET …/work-plan`), the
// edits (workPlanEditModel), the one save (`PUT …/work-plan` with base_revision_no — the whole body, every unsaved
// change of the window at once) and what a save may answer: someone saved first (409, reload), field errors (422,
// pinned to their rows), the capability confirmation (422, sent again with the findings acknowledged), not editable
// any more (422), the Flow's AI run (423).
// - Locked (nothing can be changed, [저장] off): the opener's read-only state or Flow run lock, the Flow's AI run
//   (the run read documentAiWindows follows), an upload of this document in progress (documentEditRegistry), the
//   server's editable / edit_locked_reason, and a save the server refused for good (422 detail not editable, 409
//   detail the Flow discarded — kept, since the read's editable does not check the discard). Nothing is sent while
//   locked; the server checks again anyway. A refused save keeps the edits and reads the lock state again.
// - Reading again over a shown plan ([다시 읽기] after the person dropped their edits) locks every input until the
//   answer lands: what is typed meanwhile would be replaced by it.
// - External changes: the window's project events and its polling (useDocumentWindowEvents, called by the window)
//   ask for `refresh()`. A clean window takes the new plan; a window with unsaved edits keeps them and says a newer
//   revision exists (its save would answer 409) — nothing a person typed is replaced without asking. Every refresh
//   (and `refreshActivity()`, the window's Flow / record events) reads the Flow's live AI run again, so a run started
//   in another tab locks the window without a save first, and its end unlocks it.
// - The window registers with the document edit registry (as the document windows do), so an upload of this
//   document waits while it holds unsaved edits, and a finished upload is read again here.
// - The Step window edits one row through `stepSession(rowId)`: a copy of the row's pre-instruction values,
//   and `apply` that puts its values on that row only (parent dirty; the server PUT stays the parent's).
// - the earlier change the earlier implementation: a row's review is set by the main window's review popover (`setStepReview`, the server's
//   review_count_choices, the reviewer picker `reviewerOptions`) straight on the draft; the Step window no longer
//   carries it, so a Step window's save or cancel never writes over a review set meanwhile. Its target names the row
//   by its card and document (cardType / cardOrdinal) and its place among the shown rows — the Step key stays inside.
// - Card moves take the screen's positions among the shown cards (DS / T2 cards are not drawn);
//   the model puts the shown cards back into their slots of the plan, so a hidden card keeps its place.
// - the earlier change the earlier implementation: JSON on the client only (workPlanJson). `exportJson` is the draft as the save would send it;
//   `importJson` puts a checked JSON in the draft's place as an edit (dirty; nothing is sent — the save is the one PUT,
//   whose server check is the final one). Not while locked or while a Step window holds edits; the Step windows open
//   on the plan it replaces lose their row (the plan epoch moves, as on a read of another plan).
// - the earlier change the earlier implementation (D-1 · D-2 · D-3): the plan of a WP card in its Flow's run (`card`, the opener's reader —
//   workPlanCardTarget: open with no result and the plan on its line, or in review with the plan as its result) is the
//   person's to write: its content locks only on the Flow's ownership conflict or the card's own AI (its running
//   executions, a document AI run on the plan), besides the server's editable, an upload and a refused save. The revision
//   view and the run lock stay structure locks: 「지시 생략」 (and its deploy) still reads them (`structureLockReason`).
//   [제출] (`submit`, workPlanSubmitState: never with unsaved edits) is the existing server path — on the open card the
//   card line write of its plan line (cardLineWrite, no body: the card's own draft is registered with the node's token),
//   on a rejected plan `mark_revised`; then the opener reads its Flow again and the plan is read again.
// - 「지시 생략」 and its deploy: workPlanEditorOmit.
import { subscribeAiProvidersChanged } from '@shared/aiProvidersChanged'
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import {
  cardLineErrorOf,
  cardLineWrite,
  reviewErrorOf,
  reviewMarkRevised,
  workPlanEditRead,
  workPlanErrorOf,
  workPlanSave,
  workPlanSaveFailureOf,
  type WorkPlanCapabilityFinding,
  type WorkPlanErrorKind,
  type WorkPlanSaveFailure,
} from '@/features/document'
import type { WpFieldError } from '@shared/workPlanErrors'
import type { SelectOption } from '@/components/ui/Select.vue'
import { documentAiActivityOf, documentAiRunning, readDocumentAiActivity } from '@/features/documentWindow/documentAiWindows'
import { documentIoGuarded, registerDocumentEditEntry } from '@/features/documentWindow/documentEditRegistry'
import {
  applyDefaults as applyDefaultsTo,
  applyQuantity,
  applyStepDraft,
  bodyOf,
  cardType,
  pairedDesignBody,
  instructionEligible,
  setInstructionMode as setInstructionModeIn,
  canMoveShownCardBy,
  draftOf,
  editBodyOf,
  errorsByRow,
  moveShownCard,
  planQuantity,
  providerName,
  providerOptions,
  rowOf,
  savedDraft,
  setDefaultNote as setDefaultNoteIn,
  setDefaultProvider as setDefaultProviderIn,
  setStepNote as setStepNoteIn,
  setStepProvider as setStepProviderIn,
  setStepReview as setStepReviewIn,
  shownCardsOf,
  stepDraftOf,
  toWorkPlanEditView,
  unassignedSteps,
  unitOf,
  workPlanCardAiRunning,
  workPlanCardTarget,
  workPlanLockReason,
  workPlanSubmitFailure,
  workPlanSubmitState,
  type WorkPlanDraft,
  type WorkPlanEditView,
  type WorkPlanLockReason,
  type WorkPlanRefusal,
  type WorkPlanSubmitFailure,
  type WorkPlanSubmitState,
} from './workPlanEditModel'
import { readWorkPlanJson, workPlanJsonText } from './workPlanJson'
import { useWorkPlanOmit } from './workPlanEditorOmit'
import type {
  WorkPlanEditor,
  WorkPlanEditorNotice,
  WorkPlanEditorOptions,
  WorkPlanEditorPhase,
  WorkPlanJsonImportResult,
  WorkPlanPendingQuantity,
  WorkPlanStepEditSession,
  WorkPlanStepEditTarget,
} from './workPlanEditorTypes'

export type {
  WorkPlanEditor,
  WorkPlanEditorNotice,
  WorkPlanEditorOptions,
  WorkPlanEditorPhase,
  WorkPlanJsonImportResult,
  WorkPlanOmitOutcome,
  WorkPlanPendingQuantity,
  WorkPlanStepApplyStatus,
  WorkPlanStepEditSession,
  WorkPlanStepEditTarget,
} from './workPlanEditorTypes'

export function useWorkPlanEditor(options: WorkPlanEditorOptions): WorkPlanEditor {
  const phase = ref<WorkPlanEditorPhase>('loading')
  const loadError = ref<WorkPlanErrorKind | null>(null)
  const unreadableRaw = ref<string | null>(null)
  const view = shallowRef<WorkPlanEditView | null>(null)
  const draft = shallowRef<WorkPlanDraft | null>(null)
  const dirty = ref(false)
  const saving = ref(false)
  const reloading = ref(false)
  /** A save the server refused for good; 'disposed' stays for the window's life (the read cannot tell). */
  const refused = ref<WorkPlanRefusal | null>(null)
  const failure = shallowRef<WorkPlanSaveFailure | null>(null)
  const rowErrors = shallowRef<Readonly<Record<string, readonly WpFieldError[]>>>({})
  const topErrors = shallowRef<readonly WpFieldError[]>([])
  const capability = shallowRef<readonly WorkPlanCapabilityFinding[] | null>(null)
  const externalRevision = ref<number | null>(null)
  const pendingQuantity = shallowRef<WorkPlanPendingQuantity | null>(null)
  const notice = shallowRef<WorkPlanEditorNotice | null>(null)
  /** Old row id → the id it has now (a new card named by a save). */
  const aliases = new Map<string, string>()
  const sessionStops = new Set<() => void>()
  const alive = ref(true)
  const planEpoch = ref(0)
  // Request order: only the latest read may set the view.
  let generation = 0
  /** The Flow's live AI run read on its way (one at a time). */
  let activityRead: Promise<unknown> | null = null

  const aiRunning = computed(() => {
    const groupId = options.groupId()
    return groupId !== null && documentAiActivityOf(groupId)?.active === true
  })

  const card = computed(() => options.card?.() ?? null)
  const cardTarget = computed(() => workPlanCardTarget(options.docId(), card.value))
  const submitting = ref(false)
  const retrySubmission = ref(false)
  const submittedRevision = ref<string | null>(null)

  const refusalText = computed<string | null>(() => options.refusal?.() ?? null)
  const lockInput = () => ({
    external: options.external(),
    aiRunning: aiRunning.value,
    uploadGuarded: documentIoGuarded(options.docId()),
    editable: view.value?.editable ?? true,
    editLockedReason: view.value?.editLockedReason ?? null,
    refused: refused.value,
    permission: refusalText.value !== null,
  })
  const lockReason = computed<WorkPlanLockReason | null>(() => {
    const own = card.value
    return workPlanLockReason({
      ...lockInput(),
      card: cardTarget.value && own ? { conflict: own.conflict, aiRunning: workPlanCardAiRunning(own, documentAiRunning(options.docId())) } : null,
    })
  })
  /** flowgate.v02.0083 T#3: the structure actions (「지시 생략」, its deploy) keep the opener's verdict as before. */
  const structureLockReason = computed<WorkPlanLockReason | null>(() => lockReason.value ?? workPlanLockReason(lockInput()))
  const inputsLocked = computed(
    () =>
      phase.value !== 'ready' ||
      draft.value === null ||
      lockReason.value !== null ||
      saving.value ||
      reloading.value ||
      submitting.value ||
      capability.value !== null,
  )
  const canSave = computed(() => (dirty.value || (submitState.value.enabled && submittedRevision.value !== `${submitState.value.action}:${view.value?.revisionNo}`)) && !inputsLocked.value && !options.stepPending?.())
  const unassigned = computed(() => (draft.value ? unassignedSteps(draft.value) : 0))
  const started = () => view.value?.startedCardIds ?? new Set<string>()

  function clearSaveState(): void {
    failure.value = null
    rowErrors.value = {}
    topErrors.value = []
  }

  function readActivity(): void {
    const groupId = options.groupId()
    if (groupId === null || activityRead !== null) return
    activityRead = readDocumentAiActivity(groupId).finally(() => {
      activityRead = null
    })
  }

  function take(next: WorkPlanEditView): void {
    if (draft.value && JSON.stringify(bodyOf(draft.value)) !== JSON.stringify(next.body)) planEpoch.value += 1
    view.value = next
    // A plan read anew may be editable again; a discarded Flow is not (the read does not say so).
    if (refused.value !== 'disposed') refused.value = null
    draft.value = draftOf(pairedDesignBody(next.body))
    dirty.value = false
    capability.value = null
    externalRevision.value = null
    pendingQuantity.value = null
    clearSaveState()
    phase.value = 'ready'
    loadError.value = null
    unreadableRaw.value = null
  }

  async function load(): Promise<boolean> {
    const seq = ++generation
    // Over a shown plan the inputs wait for the answer: it replaces the draft, and what is typed meanwhile with it.
    if (view.value === null) phase.value = 'loading'
    else reloading.value = true
    readActivity()
    try {
      const answer = await workPlanEditRead(options.docId())
      if (seq !== generation || !alive.value) return false
      take(toWorkPlanEditView(answer))
      void readDeployStatus()
      return true
    } catch (error) {
      if (seq !== generation || !alive.value) return false
      const kind = workPlanErrorOf(error).kind
      view.value = null
      draft.value = null
      dirty.value = false
      loadError.value = kind
      if (kind === 'unreadable') {
        const raw = (error as { response?: { data?: { raw?: unknown } } })?.response?.data?.raw
        unreadableRaw.value = typeof raw === 'string' ? raw : null
        phase.value = 'unreadable'
      } else phase.value = 'error'
      return false
    } finally {
      // A later read (or the window closing) owns the flag now.
      if (seq === generation) reloading.value = false
    }
  }

  // Refresh only the registered choices: keep the draft, revision and any Step window edits.
  let providerRequest = 0
  sessionStops.add(subscribeAiProvidersChanged(() => { void refreshProviderChoices() }))
  async function refreshProviderChoices(): Promise<void> {
    const request = ++providerRequest
    const docId = options.docId()
    try {
      const answer = toWorkPlanEditView(await workPlanEditRead(docId))
      if (!alive.value || request !== providerRequest || options.docId() !== docId || !view.value) return
      view.value = { ...view.value, registered: answer.registered }
    } catch {
      // Keep the draft and last usable choices when a background read fails.
    }
  }

  async function refresh(): Promise<void> {
    readActivity()
    // A read again is on its way and brings the server's state itself.
    if (reloading.value) return
    if (phase.value !== 'ready' || saving.value) {
      if (phase.value !== 'ready' && phase.value !== 'loading') await load()
      return
    }
    if (!dirty.value && !options.stepPending?.()) {
      const seq = ++generation
      try {
        const answer = await workPlanEditRead(options.docId())
        // A person may have started editing while the read was on its way: their edit wins.
        if (seq !== generation || !alive.value || dirty.value || options.stepPending?.() || saving.value) return
        take(toWorkPlanEditView(answer))
      } catch {
        // A failed background read keeps what is shown; the next signal reads again.
      }
      return
    }
    await readVerdict()
  }

  /** Reads the server's lock verdict and revision again; the window's body, draft and base revision stay. */
  async function readVerdict(): Promise<void> {
    const seq = generation
    try {
      const fresh = toWorkPlanEditView(await workPlanEditRead(options.docId()))
      const current = view.value
      if (seq !== generation || !alive.value || current === null) return
      // The new lock verdict and started cards count now; the body and its revision stay the window's.
      view.value = { ...fresh, revisionNo: current.revisionNo, body: current.body }
      externalRevision.value = fresh.revisionNo !== current.revisionNo ? fresh.revisionNo : null
    } catch {
      // as above
    }
  }

  async function send(acks: readonly string[]): Promise<'saved' | 'capability' | 'failed' | 'blocked'> {
    const current = view.value
    const sending = draft.value
    if (!current || !sending || saving.value || submitting.value || reloading.value || phase.value !== 'ready' || lockReason.value !== null || options.stepPending?.()) return 'blocked'
    let reread = false
    saving.value = true
    clearSaveState()
    notice.value = null
    // A background read started before the save must not land after it.
    generation += 1
    try {
      const answer = await workPlanSave(options.docId(), { baseRevisionNo: current.revisionNo, body: bodyOf(sending), capabilityWarningAcks: acks })
      if (!alive.value) return 'saved'
      const revisionNo = typeof answer.revision_no === 'number' ? answer.revision_no : current.revisionNo + 1
      const savedBody = editBodyOf(answer.body ?? bodyOf(sending))
      const { draft: next, renamed } = savedDraft(sending, savedBody)
      for (const [from, to] of renamed) aliases.set(from, to)
      view.value = {
        ...current,
        revisionNo,
        title: typeof answer.title === 'string' && answer.title ? answer.title : current.title,
        docReviewStatus: typeof answer.doc_review_status === 'string' ? answer.doc_review_status : current.docReviewStatus,
        body: savedBody,
      }
      draft.value = next
      dirty.value = false
      capability.value = null
      externalRevision.value = null
      const left = unassignedSteps(next)
      notice.value = left > 0
        ? { key: 'saved_unassigned', params: { revision: revisionNo, n: left }, tone: 'warning' }
        : { key: 'saved', params: { revision: revisionNo }, tone: 'success' }
      options.saved?.(revisionNo)
      // 「지시 생략」 reads the status itself, for its deploy.
      if (omitting.value === null) void readDeployStatus()
      return 'saved'
    } catch (error) {
      if (!alive.value) return 'failed'
      const reason = workPlanSaveFailureOf(error)
      if (reason.kind === 'capability') {
        capability.value = reason.findings
        return 'capability'
      }
      capability.value = null
      failure.value = reason
      if (reason.kind === 'validation' && draft.value) {
        const pinned = errorsByRow(draft.value, reason.errors)
        rowErrors.value = pinned.rows
        topErrors.value = pinned.top
      }
      if (reason.kind === 'ai_running') readActivity()
      if (reason.kind === 'not_editable' || reason.kind === 'disposed') {
        // The server's verdict changed under the window: locked from now on (nothing more is sent), and the lock
        // state is read again once the save is over (the edits stay).
        refused.value = reason.kind
        reread = true
      }
      return 'failed'
    } finally {
      saving.value = false
      if (reread && alive.value) void readVerdict()
    }
  }

  // Save is the only user action. The existing result path starts review and propagation.
  async function saveAndAdvance(acks: readonly string[]): Promise<'saved' | 'capability' | 'failed' | 'blocked'> {
    if (inputsLocked.value && capability.value === null) return 'blocked'
    if (!dirty.value && submittedRevision.value === `${submitState.value.action}:${view.value?.revisionNo}`) return 'blocked'
    const result = retrySubmission.value && !dirty.value ? 'saved' : await send(acks)
    if (result !== 'saved' || !alive.value) return result
    if (submitState.value.enabled) {
      const key = `${submitState.value.action}:${view.value?.revisionNo}`
      const outcome = await submit()
      if (outcome === 'submitted') submittedRevision.value = key
      retrySubmission.value = outcome === 'failed'
      if (outcome !== 'submitted') return 'failed'
    }
    return 'saved'
  }
  const save = () => saveAndAdvance([])
  const confirmCapability = () => (capability.value ? saveAndAdvance(capability.value.map((finding) => finding.stepKey)) : Promise.resolve('blocked' as const))

  const submitState = computed<WorkPlanSubmitState>(() =>
    workPlanSubmitState({
      target: cardTarget.value,
      docReviewStatus: view.value?.docReviewStatus ?? null,
      lockReason: lockReason.value,
      inputsLocked: inputsLocked.value,
      dirty: dirty.value || options.stepPending?.() === true,
      busy: submitting.value,
    }),
  )

  /** flowgate.v02.0083 T#3 — [제출]: the existing server path of the state the card is in (never a new one). */
  async function submit(): Promise<'submitted' | 'failed' | 'blocked'> {
    const state = submitState.value
    const own = card.value
    if (!state.enabled || own === null) return 'blocked'
    submitting.value = true
    notice.value = null
    try {
      if (state.action === 'write') await cardLineWrite(own.flowId, own.nodeKey, 'plan', null)
      else await reviewMarkRevised(options.docId())
      if (!alive.value) return 'submitted'
      notice.value = { key: 'submitted', tone: 'success' }
      return 'submitted'
    } catch (error) {
      if (!alive.value) return 'failed'
      let kind: WorkPlanSubmitFailure
      if (state.action === 'write') kind = workPlanSubmitFailure(cardLineErrorOf(error))
      else {
        const refused = reviewErrorOf(error)
        kind = workPlanSubmitFailure({ status: refused.status, code: refused.code, network: refused.kind === 'network' })
      }
      notice.value = { key: 'submit_failed', tone: 'warning', detail: `submit.failure.${kind}` }
      if (kind === 'ai_running' || kind === 'ai_working') readActivity()
      return 'failed'
    } finally {
      submitting.value = false
      if (alive.value) {
        // The card moved on (or was found to have): its Flow and the plan are read again.
        options.submitted?.()
        void refresh()
      }
    }
  }
  function cancelCapability(): void {
    capability.value = null
  }

  function edit(change: (current: WorkPlanDraft) => WorkPlanDraft): boolean {
    const current = draft.value
    if (!current || inputsLocked.value) return false
    const next = change(current)
    if (next === current) return false
    draft.value = next
    dirty.value = true
    return true
  }

  function setQuantity(type: string, next: number): void {
    const current = draft.value
    if (!current || inputsLocked.value) return
    const plan = planQuantity(current, type, next, started())
    if (plan.status === 'blocked_started') {
      notice.value = { key: 'quantity_blocked_started', params: { type }, tone: 'warning' }
      return
    }
    if (plan.status === 'unsupported') {
      notice.value = { key: 'quantity_unsupported', params: { type }, tone: 'warning' }
      return
    }
    if (plan.status !== 'ok') return
    if (plan.valueSteps > 0) {
      pendingQuantity.value = { type, count: plan.count, valueSteps: plan.valueSteps }
      return
    }
    edit((d) => applyQuantity(d, type, plan.count, started()))
  }

  function confirmQuantity(): void {
    const pending = pendingQuantity.value
    pendingQuantity.value = null
    if (pending) edit((d) => applyQuantity(d, pending.type, pending.count, started()))
  }

  function cancelQuantity(): void {
    pendingQuantity.value = null
  }

  function moveCard(from: number, to: number): void {
    const current = draft.value
    if (!current || inputsLocked.value) return
    const result = moveShownCard(current, from, to, started())
    if (result.status === 'moved') edit(() => result.draft)
    else if (result.status === 'started') notice.value = { key: 'move_started', tone: 'warning' }
    else if (result.status === 'before_started') notice.value = { key: 'move_before_started', tone: 'warning' }
  }

  function canMoveCardBy(position: number, delta: number): boolean {
    return !!draft.value && !inputsLocked.value && canMoveShownCardBy(draft.value, position, delta, started())
  }

  function moveCardBy(position: number, delta: number): void {
    if (canMoveCardBy(position, delta)) moveCard(position, position + delta)
  }

  const nameOf = (providerId: string, snapshot: string | null = null) =>
    view.value ? providerName(view.value, providerId, snapshot) : snapshot ?? providerId

  function setStepProvider(rowId: string, providerId: string | null): void {
    edit((d) => setStepProviderIn(d, rowId, providerId, providerId ? nameOf(providerId) : null))
  }

  function setInstructionMode(rowId: string, omitted: boolean): void {
    const current = draft.value
    const row = current && rowOf(current, rowId)
    if (!current || !row || started().has(current.cards[row.cardIndex].id)) return
    edit((value) => setInstructionModeIn(value, rowId, omitted))
  }

  function setStepNote(rowId: string, note: string): void {
    edit((d) => setStepNoteIn(d, rowId, note))
  }

  const reviewCountChoices = (): readonly number[] => view.value?.reviewCountChoices ?? [0]

  function setStepReview(rowId: string, reviewCount: number, reviewerProviderId: string | null): void {
    const current = draft.value
    const row = current ? rowOf(current, rowId) : null
    // Only what the picker offers: the server's counts, or the row's own count kept as it is.
    if (!row || (!reviewCountChoices().includes(reviewCount) && reviewCount !== (row.step.review_count ?? 0))) return
    edit((d) => setStepReviewIn(d, rowId, reviewCount, reviewerProviderId, (id) => nameOf(id)))
  }

  function reviewerOptions(emptyLabel: string, unavailable: (name: string) => string): SelectOption[] {
    return pickerOptions((draft.value?.cards ?? []).flatMap((card) => card.steps.map((step) => step.reviewer_provider_id)), emptyLabel, unavailable)
  }

  function setDefaultProvider(providerId: string | null): void {
    edit((d) => setDefaultProviderIn(d, providerId))
  }

  function setDefaultNote(note: string): void {
    edit((d) => setDefaultNoteIn(d, note))
  }

  function applyDefaults(): void {
    if (edit((d) => applyDefaultsTo(d, (id) => nameOf(id)))) notice.value = { key: 'applied_defaults', tone: 'success' }
  }

  function pickerOptions(used: readonly (string | null)[], emptyLabel: string, unavailable: (name: string) => string): SelectOption[] {
    return view.value ? providerOptions({ registered: view.value.registered, body: draft.value?.body ?? view.value.body }, used, emptyLabel, unavailable) : [{ value: '', label: emptyLabel }]
  }

  const resolve = (rowId: string): string => {
    let id = rowId
    for (let hops = 0; aliases.has(id) && hops < 8; hops++) id = aliases.get(id) as string
    return id
  }

  function stepTarget(rowId: string): WorkPlanStepEditTarget | null {
    const current = draft.value
    if (!current || !alive.value) return null
    const row = rowOf(current, resolve(rowId))
    if (!row) return null
    const head = current.cards[row.cardIndex].steps[0]
    const shown = shownCardsOf(current).flatMap((card) => card.rows).find((item) => item.rowId === row.rowId)
    return {
      docId: options.docId(),
      rowId: row.rowId,
      stepKey: row.step.key,
      stepNo: shown?.no ?? row.no,
      type: row.step.type,
      pairRole: row.step.pair_role,
      cardType: cardType(current.cards[row.cardIndex]),
      cardUnit: unitOf(current.body, cardType(current.cards[row.cardIndex])),
      cardOrdinal: head.ordinal,
    }
  }

  function stepSession(rowId: string): WorkPlanStepEditSession {
    const epoch = planEpoch.value
    const valid = ref(true)
    // Deletion is permanent for this session, even if a quantity restore reuses the card id.
    // A server reload replacing the body cannot rebind legacy key-based identities either.
    const stop = watch(() => [planEpoch.value, stepTarget(rowId)] as const, ([nextEpoch, target]) => {
      if (nextEpoch !== epoch || target === null) valid.value = false
    }, { flush: 'sync' })
    sessionStops.add(stop)
    return {
      target: () => valid.value ? stepTarget(rowId) : null,
      snapshot: () => (draft.value && alive.value && valid.value ? stepDraftOf(draft.value, resolve(rowId)) : null),
      apply(values) {
        if (!alive.value || !draft.value || !valid.value) return 'gone'
        if (inputsLocked.value) return 'locked'
        const result = applyStepDraft(draft.value, resolve(rowId), values)
        if (result.status !== 'applied') return result.status
        if (result.draft !== draft.value) {
          draft.value = result.draft
          dirty.value = true
        }
        return 'applied'
      },
      locked: () => !alive.value || inputsLocked.value,
      lockReason: () => lockReason.value,
      alive: () => alive.value,
      preInstructionMaxChars: () => view.value?.preInstructionMaxChars ?? 20000,
      attachmentMaxBytes: () => view.value?.attachmentMaxBytes ?? 0,
      refreshLocks: (reason) => {
        if (reason) refused.value = reason
        readActivity()
        void readVerdict()
      },
      attachmentStepKey: () => {
        if (!valid.value || !alive.value || !draft.value || !view.value) return null
        const row = rowOf(draft.value, resolve(rowId))
        if (!row || !instructionEligible(row.step)) return null
        const card = draft.value.cards[row.cardIndex]
        return view.value.body.steps.find((step) => step.card_id === card.id
          && (step.pair_role === row.step.pair_role
            || (row.step.pair_role === 'result' && step.pair_role === 'single')))?.key ?? null
      },
    }
  }

  const { deployStatus, omitting, readDeployStatus, omitState, omitStep, stop: stopOmit } = useWorkPlanOmit({
    options,
    view,
    draft,
    dirty,
    notice,
    capability,
    failure,
    alive,
    inputsLocked,
    structureLockReason,
    resolve,
    send,
  })


  function exportJson(): string | null {
    return draft.value ? workPlanJsonText(draft.value) : null
  }

  function importJson(text: string): WorkPlanJsonImportResult {
    const current = draft.value
    if (!current || inputsLocked.value) return { status: 'locked' }
    // A Step window's edits are for a row of this plan: they are saved or dropped first.
    if (options.stepPending?.()) return { status: 'step_pending' }
    const read = readWorkPlanJson(text, current, started())
    if (!read.ok) return { status: 'invalid', issues: read.issues }
    const next = draftOf(pairedDesignBody(read.body))
    if (JSON.stringify(bodyOf(next)) === JSON.stringify(bodyOf(current))) {
      notice.value = { key: 'imported_unchanged', tone: 'success' }
      return { status: 'unchanged' }
    }
    draft.value = next
    dirty.value = true
    pendingQuantity.value = null
    clearSaveState()
    // Another plan: the Step windows open on the replaced one lose their row.
    planEpoch.value += 1
    notice.value = { key: 'imported', tone: 'success' }
    return { status: 'imported' }
  }

  // An upload of this document waits while the window holds unsaved edits; a finished one is read again here.
  const unregister = registerDocumentEditEntry({
    related: () => [options.docId()],
    editor: () => (phase.value === 'ready' ? 'ready' : phase.value === 'loading' ? 'loading' : 'error'),
    dirty: () => dirty.value || options.stepPending?.() === true,
    saving: () => saving.value,
    onGuard: () => {},
    onRelease: () => {},
    reflect: async () => {
      if (dirty.value || options.stepPending?.() || saving.value) return 'skipped'
      return (await load()) ? 'ok' : 'failed'
    },
  })

  function dispose(): void {
    if (!alive.value) return
    alive.value = false
    for (const stop of sessionStops) stop()
    sessionStops.clear()
    generation += 1
    stopOmit()
    unregister()
  }

  onScopeDispose(dispose)

  return {
    phase,
    loadError,
    unreadableRaw,
    view,
    draft,
    dirty,
    saving,
    reloading,
    lockReason,
    refusalText,
    cardTarget,
    submitState,
    submitting,
    inputsLocked,
    canSave,
    failure,
    rowErrors,
    topErrors,
    capability,
    externalRevision,
    pendingQuantity,
    notice,
    unassigned,
    load,
    refresh,
    refreshActivity: readActivity,
    save,
    confirmCapability,
    submit,
    cancelCapability,
    setQuantity,
    confirmQuantity,
    cancelQuantity,
    moveCard,
    moveCardBy,
    canMoveCardBy,
    cardStarted: (cardId) => started().has(cardId),
    setStepProvider,
    setStepNote,
    setInstructionMode,
    setStepReview,
    reviewCountChoices,
    reviewerOptions,
    setDefaultProvider,
    setDefaultNote,
    applyDefaults,
    providerOptions: pickerOptions,
    providerName: nameOf,
    stepTarget,
    stepSession,
    exportJson,
    importJson,
    deployStatus,
    omitting,
    omitState,
    omitStep,
    dismissNotice: () => {
      notice.value = null
    },
    dispose,
  }
}
