import { designInstructionStep, rowsOf, type WorkPlanDraft, type WorkPlanEditStep } from './workPlanDraft'

// --- Omit instruction ----------------------------------------------------------
// One click on a row puts the fixed text 「승인 되었습니다」 in its Step's pre-instruction (the parent draft, as a person's
// edit), saves the plan once and deploys it (first / add): the card's instruction line — the 「설계 지시」 (DS) line of a
// design card — gets that text, and the run approves it without an instruction AI (approve_instruction or the card
// approval). It never sets the card setting instruction=omit and never approves anything itself.

/** The pre-instruction 「지시 생략」 writes (the same in every locale: the run reads it, not a person). */
export const WORK_PLAN_OMIT_TEXT = '승인 되었습니다'

/** Instruction Steps 「지시 생략」 is offered on (N · T; not TS, whose card has no instruction line, and not hidden T2). */
const OMIT_INSTRUCTION_TYPES: ReadonlySet<string> = new Set(['N', 'T'])
/** Design Steps it is offered on (their own pre-instruction is the card's 「설계 지시」; not the hidden DS). */
const OMIT_DESIGN_TYPES: ReadonlySet<string> = new Set(['D', 'P', 'L', 'DB'])

/** The row offers 「지시 생략」: an N / T instruction Step or a D / P / L / DB Step, not locked. */
export function omitEligible(step: Pick<WorkPlanEditStep, 'type' | 'pair_role' | 'locked'>): boolean {
  if (step.locked) return false
  if (step.pair_role === 'instruction') return OMIT_INSTRUCTION_TYPES.has(step.type) || designInstructionStep(step)
  if (step.pair_role === 'single') return OMIT_DESIGN_TYPES.has(step.type)
  return false
}

/** The Step's pre-instruction text or attachment is set (either one: 「지시 생략」 never writes over it). */
export function stepInstructionSet(step: Pick<WorkPlanEditStep, 'pre_instruction_text' | 'pre_instruction_attachment'>): boolean {
  return (step.pre_instruction_text ?? '').trim() !== '' || !!step.pre_instruction_attachment
}

export interface WorkPlanOmitInput {
  readonly step: WorkPlanEditStep
  readonly lockReason: WorkPlanLockReason | null
  /** No control may change the plan now (a save, a read again, a capability confirmation, not ready). */
  readonly inputsLocked: boolean
  /** The window or one of its Step windows holds unsaved edits. */
  readonly dirty: boolean
  /** The row's own Step window is open. */
  readonly stepOpen: boolean
  /** The status read says the plan can deploy (a card plan, an allowed Flow, no run lock); false when it failed. */
  readonly deployable: boolean
  /** A 「지시 생략」 is on its way. */
  readonly busy: boolean
  /** The row's last 「Skip instruction」 was saved but its deploy failed: the button offers 「Retry expansion」. */
  readonly retry: boolean
}

export interface WorkPlanOmitState {
  readonly visible: boolean
  readonly enabled: boolean
  /** `omit` (one click: write, save, deploy) or `retry` (the deploy again, no save). */
  readonly action: 'omit' | 'retry'
  /** Message key (this window's) of why it is off, or null. */
  readonly reason: string | null
}

/** Whether a row's 「지시 생략」 is shown and usable now, and why not. */
export function workPlanOmitState(input: WorkPlanOmitInput): WorkPlanOmitState {
  const action = input.retry ? 'retry' : 'omit'
  if (!omitEligible(input.step)) return { visible: false, enabled: false, action, reason: null }
  const off = (reason: string): WorkPlanOmitState => ({ visible: true, enabled: false, action, reason })
  // One at a time: the row on its way (its text already in the draft) says so rather than 「내용 있음」.
  if (input.busy) return off('omit.reason.busy')
  if (!input.retry && stepInstructionSet(input.step)) return off('omit.reason.has_content')
  if (input.lockReason) return off(`lock.${input.lockReason}`)
  if (input.inputsLocked) return off('omit.reason.busy')
  if (input.dirty) return off('omit.reason.dirty')
  if (input.stepOpen) return off('omit.reason.step_open')
  if (!input.retry && !input.deployable) return off('omit.reason.not_deployable')
  return { visible: true, enabled: true, action, reason: null }
}

/** One card of a deploy preview or execution, as far as 「지시 생략」 reads it (WorkPlanDeployCardResult). */
export interface WorkPlanOmitDeployCard {
  readonly cardId: string
  readonly result: string
  readonly instruction: string | null
}

/**
 * What a deploy answer says of one card's instruction: written (instruction_write on its created / deployed card), kept
 * as it was (instruction_kept), not written because the card is of another type (kept_type_mismatch), placed more than
 * once (kept_duplicate) or of an unregistered document type (skipped_type), or not shown at all (unconfirmed).
 */
export type WorkPlanOmitCardVerdict = 'written' | 'kept' | 'mismatch' | 'duplicate' | 'unregistered' | 'unconfirmed'

export function omitCardVerdict(cards: readonly WorkPlanOmitDeployCard[], cardId: string): WorkPlanOmitCardVerdict {
  const own = cards.filter((card) => card.cardId === cardId)
  if (own.some((card) => card.result === 'kept_type_mismatch')) return 'mismatch'
  if (own.some((card) => card.result === 'kept_duplicate')) return 'duplicate'
  if (own.some((card) => card.result === 'skipped_type')) return 'unregistered'
  const placed = own.find((card) => card.result === 'create' || card.result === 'already_deployed')
  if (placed?.instruction === 'instruction_kept') return 'kept'
  if (placed?.instruction === 'instruction_write') return 'written'
  return 'unconfirmed'
}

// --- Lock ---------------------------------------------------------------------------------------------------

/**
 * Why the plan cannot be edited now, first reason first: the opener's read-only state (ownership / revision view),
 * the Flow's run lock, the Flow's AI run, an upload of this document in progress, an upload that may have left the
 * view stale, final approval, status, and a save the server refused although its read still said editable (422
 * detail: not editable; 409 detail: the Flow was discarded — the read's editable does not check that). null when it
 * can be edited.
 */
export type WorkPlanLockReason = 'permission' | 'read_only' | 'run_locked' | 'ai_running' | 'upload' | 'final_approved' | 'status' | 'not_editable' | 'disposed'

/** A save the server refused for good (not a conflict or a field error): the window stays locked. */
export type WorkPlanRefusal = 'not_editable' | 'disposed'

export interface WorkPlanLockInput {
  /** the server refuses changing the card's documents (`project.document.update`) — locks first. */
  readonly permission?: boolean
  readonly external: 'read_only' | 'run_locked' | null
  readonly aiRunning: boolean
  readonly uploadGuarded: boolean
  readonly editable: boolean
  readonly editLockedReason: string | null
  readonly refused?: WorkPlanRefusal | null
  /**
   * (D-1): the plan is its run card's own (workPlanCardTarget) — then only the Flow's ownership
   * conflict and the card's own AI (its write or its review) lock the content, not `external` (the revision view, the
   * run lock: structure locks) nor `aiRunning` (the Flow's AI run). Absent or null: the plan locks as before.
   */
  readonly card?: { readonly conflict: boolean; readonly aiRunning: boolean } | null
}

export function workPlanLockReason(input: WorkPlanLockInput): WorkPlanLockReason | null {
  if (input.permission) return 'permission'
  if (input.card) {
    if (input.card.conflict) return 'read_only'
    if (input.card.aiRunning) return 'ai_running'
  } else {
    if (input.external) return input.external
    if (input.aiRunning) return 'ai_running'
  }
  if (input.uploadGuarded) return 'upload'
  if (!input.editable) return input.editLockedReason === 'final_approved' ? 'final_approved' : 'status'
  return input.refused ?? null
}

// --- The run card's own plan -----------------------------------------------------------

/**
 * A WP card of a Flow's run as the Designer knows it now (the opener's reader of the Center session): its node, its latest
 * node run (state, bound result, running AI executions), the document its 「작업계획」 line shows and whether the Flow is
 * read only for an ownership conflict.
 */
export interface WorkPlanRunCard {
  readonly flowId: string
  readonly nodeKey: string
  readonly status: string | null
  readonly resultDocId: string | null
  readonly runningExecutionCount: number
  readonly lineDocId: string | null
  readonly conflict: boolean
}

/**
 * Whether the plan is its run card's own (D-1): `write` — the card is open with no result and the plan is its line's
 * document (the person writes it, then [제출] registers it); `revise` — the card is in review with the plan as its result
 * (the author revises it after a rejection). null: any other plan (it locks as before).
 */
export type WorkPlanCardTarget = 'write' | 'revise'

export function workPlanCardTarget(docId: string, card: WorkPlanRunCard | null | undefined): WorkPlanCardTarget | null {
  if (!card || !docId) return null
  if (card.status === 'open' && !card.resultDocId && card.lineDocId === docId) return 'write'
  if (card.status === 'review' && card.resultDocId === docId) return 'revise'
  return null
}

/** The card's own AI works on it (its write or its review: running executions) or a document AI run on the plan. */
export function workPlanCardAiRunning(card: Pick<WorkPlanRunCard, 'runningExecutionCount'>, documentAiRunning: boolean): boolean {
  return card.runningExecutionCount > 0 || documentAiRunning
}

export interface WorkPlanSubmitInput {
  readonly target: WorkPlanCardTarget | null
  /** The plan's review status as last read. */
  readonly docReviewStatus: string | null
  readonly lockReason: WorkPlanLockReason | null
  /** No control may change the plan now (a save, a read again, a capability confirmation, not ready). */
  readonly inputsLocked: boolean
  /** The window or one of its Step windows holds unsaved edits. */
  readonly dirty: boolean
  /** A [제출] is on its way. */
  readonly busy: boolean
}

export interface WorkPlanSubmitState {
  readonly visible: boolean
  readonly enabled: boolean
  /** `write`: the card line write of the open card (POST …/slots/plan/document); `mark_revised`: a rejected plan back in review. */
  readonly action: 'write' | 'mark_revised'
  /** Message key (this window's) of why it is off, or null. */
  readonly reason: string | null
}

/** [제출] of the run card's own plan (D-2 / D-3): shown, usable now, and why not (unsaved edits first save). */
export function workPlanSubmitState(input: WorkPlanSubmitInput): WorkPlanSubmitState {
  const action = input.target === 'revise' ? 'mark_revised' : 'write'
  const shown = input.target === 'write' || (input.target === 'revise' && input.docReviewStatus === 'rejected')
  if (!shown) return { visible: false, enabled: false, action, reason: null }
  const off = (reason: string): WorkPlanSubmitState => ({ visible: true, enabled: false, action, reason })
  if (input.busy) return off('submit.reason.busy')
  if (input.lockReason) return off(`lock.${input.lockReason}`)
  if (input.inputsLocked) return off('submit.reason.busy')
  if (input.dirty) return off('submit.reason.dirty')
  return { visible: true, enabled: true, action, reason: null }
}

/**
 * Why a [제출] was refused: a plan of no work set (422 empty_body), the card's own AI or review works (409
 * node_ai_working), already submitted (409 node_token_unavailable / slot_has_document), another AI run owns the Flow (423
 * GROUP_AI_RUN_LOCKED: 'Another AI is working'), the card moved on (another 409), forbidden, no answer, or other.
 */
export type WorkPlanSubmitFailure = 'empty' | 'ai_working' | 'taken' | 'ai_running' | 'conflict' | 'forbidden' | 'network' | 'other'

export function workPlanSubmitFailure(error: {
  readonly status: number | null
  readonly code: string | null
  readonly reason?: string | null
  readonly network?: boolean
}): WorkPlanSubmitFailure {
  if (error.network) return 'network'
  if (error.reason === 'empty_body') return 'empty'
  if (error.code === 'node_ai_working') return 'ai_working'
  if (error.code === 'node_token_unavailable' || error.code === 'slot_has_document') return 'taken'
  if (error.status === 423 || error.code === 'GROUP_AI_RUN_LOCKED') return 'ai_running'
  if (error.status === 409) return 'conflict'
  if (error.status === 403) return 'forbidden'
  return 'other'
}

/** Row errors of a failed save, pinned to the row identity of the Step key the server named. */
export function errorsByRow<E extends { readonly key: string | null }>(draft: WorkPlanDraft, errors: readonly E[]): { rows: Record<string, E[]>; top: E[] } {
  const rows: Record<string, E[]> = {}
  const top: E[] = []
  const byKey = new Map(rowsOf(draft).map((row) => [row.step.key, row.rowId]))
  for (const error of errors) {
    const rowId = error.key ? byKey.get(error.key) : undefined
    if (rowId) (rows[rowId] ??= []).push(error)
    else top.push(error)
  }
  return { rows, top }
}
