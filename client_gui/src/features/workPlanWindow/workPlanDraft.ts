import type { SelectOption } from '@/components/ui/Select.vue'

// --- Server constants (documents/constants.py, work_plan_service.py) -----------------------------------

/** Types counted in sheets (one single Step each). */
export const WORK_PLAN_SHEET_TYPES: readonly string[] = ['DS', 'D', 'P', 'L', 'DB']
/** Instruction types counted in sets (an instruction Step and its result Step). */
export const WORK_PLAN_SET_TYPES: readonly string[] = ['N', 'T', 'T2', 'TS']
/** instruction → result (WORK_PLAN_PAIR_MAP). */
export const WORK_PLAN_PAIR: Readonly<Record<string, string>> = { N: 'NR', T: 'TR', T2: 'TR2', TS: 'TSR' }
/** Steps the server assembles itself: no AI, no note, no review, no pre-instruction (WORK_PLAN_LOCKED_TYPES). */
export const WORK_PLAN_LOCKED_TYPES: ReadonlySet<string> = new Set(['TSR'])
export const WORK_PLAN_COUNT_MIN = 0
export const WORK_PLAN_COUNT_MAX = 20

/** Types the window does not draw; a T2 card carries its TR2 result with it. Display only. */
export const WORK_PLAN_HIDDEN_TYPES: ReadonlySet<string> = new Set(['DS', 'T2'])

/** The instruction type of a result type (TR → T), else the type itself. */
export function instructionTypeOf(type: string): string {
  return Object.keys(WORK_PLAN_PAIR).find((instruction) => WORK_PLAN_PAIR[instruction] === type) ?? type
}

/** The window draws Steps of this type (a result follows its instruction). */
export function typeShown(type: string): boolean {
  return !WORK_PLAN_HIDDEN_TYPES.has(instructionTypeOf(type))
}

// --- The body ------------------------------------------------------------------------------------------

export type WorkPlanPairRole = 'instruction' | 'result' | 'single'

/** A Step of the body. Fields this window does not know stay on the object as they came. */
export interface WorkPlanEditStep {
  key: string
  card_id?: string | null
  type: string
  ordinal: number
  pair_key: string | null
  pair_role: WorkPlanPairRole
  provider_id: string | null
  provider_display_name: string | null
  note: string | null
  review_count: number
  reviewer_provider_id: string | null
  reviewer_provider_display_name: string | null
  pre_instruction_text: string | null
  pre_instruction_attachment: Record<string, unknown> | null
  locked: boolean
  locked_reason: string | null
  origin: string
  /** Explicit card execution choice; absent keeps legacy behavior. Both document steps remain stored. */
  instruction_mode?: 'use' | 'omit' | null
  [field: string]: unknown
}

export interface WorkPlanEditQuantity {
  unit: 'sheet' | 'set'
  count: number
}

export interface WorkPlanEditBody {
  wp_version: number
  binding: string
  counted_types: string[]
  quantities: Record<string, WorkPlanEditQuantity>
  provider_candidates: Array<Record<string, unknown>>
  defaults: { provider_id: string | null; note: string; [field: string]: unknown }
  steps: WorkPlanEditStep[]
  [field: string]: unknown
}

/** A card: one single Step, or an instruction Step followed by its result Step. `id` never changes in a session. */
export interface WorkPlanCard {
  readonly id: string
  readonly steps: readonly WorkPlanEditStep[]
}

/** A card removed by a quantity decrease in this session, kept so raising the quantity brings it back. */
interface RemovedCard {
  readonly card: WorkPlanCard
  readonly index: number
}

/** What the window edits: the body (steps = the cards in order) and the session's removed cards. */
export interface WorkPlanDraft {
  readonly body: WorkPlanEditBody
  readonly cards: readonly WorkPlanCard[]
  /** Per type, the cards a decrease removed (last removed last); cleared by a read or a save. */
  readonly removed: Readonly<Record<string, readonly RemovedCard[]>>
}

export const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T

let tempSeq = 0
/** A temporary card id for a card the server has not named (never sent: the body carries no card_id for it). */
export function tempCardId(): string {
  tempSeq += 1
  return `tmp:${tempSeq}`
}

/** Groups Steps into cards in body order (an instruction immediately followed by its result is one card). */
export function groupSteps(steps: readonly WorkPlanEditStep[]): WorkPlanEditStep[][] {
  const out: WorkPlanEditStep[][] = []
  for (let i = 0; i < steps.length; i++) {
    const step = steps[i]
    const next = steps[i + 1]
    if (step.pair_role === 'instruction' && next && next.pair_role === 'result') {
      out.push([step, next])
      i += 1
    } else out.push([step])
  }
  return out
}

/**
 * The draft of a body read from the server (a copy: the read answer is never edited in place). A card of a legacy
 * body without card ids is named after its head Step's key as read (the server's legacy_card_id), so reading the same
 * body again gives the same row ids; the name stays on the window's side and is never sent.
 */
export function draftOf(body: WorkPlanEditBody): WorkPlanDraft {
  const copy = clone(body)
  const cards = groupSteps(copy.steps).map((steps) => ({ id: steps[0].card_id || `legacy:${steps[0].key}`, steps }))
  return { body: copy, cards, removed: {} }
}

/** v0.2 uses two stored stages for every design card. Legacy standalone DS values stay intact. */
export function cardType(card: WorkPlanCard): string {
  return designInstructionStep(card.steps[0]) ? card.steps[1].type : card.steps[0].type
}

export function pairedDesignBody(body: WorkPlanEditBody): WorkPlanEditBody {
  const copy = clone(body)
  copy.card_stage_model = 'paired'
  copy.steps = copy.steps.flatMap((step) => {
    if (step.pair_role !== 'single' || !['D', 'P', 'L', 'DB'].includes(step.type)) return [step]
    const instruction = blankStep('DS', 'instruction')
    Object.assign(instruction, {
      key: `DS${step.key}`, card_id: step.card_id, ordinal: step.ordinal, pair_key: step.key,
      provider_id: step.provider_id, provider_display_name: step.provider_display_name,
      pre_instruction_text: step.pre_instruction_text, pre_instruction_attachment: clone(step.pre_instruction_attachment ?? null),
      instruction_mode: step.instruction_mode ?? 'use',
    })
    const result = { ...step, pair_role: 'result' as const, pair_key: instruction.key }
    delete result.instruction_mode
    return [instruction, result]
  })
  return copy
}

/** The body as it is sent: a copy with the Steps of the cards in order. */
export function bodyOf(draft: WorkPlanDraft): WorkPlanEditBody {
  return clone({ ...draft.body, steps: draft.cards.flatMap((card) => card.steps) })
}

export function withCards(draft: WorkPlanDraft, cards: WorkPlanCard[], patch: Partial<WorkPlanDraft> = {}): WorkPlanDraft {
  const renumbered = renumber(cards)
  return { ...draft, ...patch, cards: renumbered, body: { ...(patch.body ?? draft.body), steps: renumbered.flatMap((card) => card.steps) } }
}

export const makeKey = (type: string, ordinal: number) => `${type}#${ordinal}`

/** Ordinals restart per type and follow the card order; keys and pair keys follow (server _structure_errors). */
export function renumber(cards: readonly WorkPlanCard[]): WorkPlanCard[] {
  const seen = new Map<string, number>()
  return cards.map((card) => {
    const head = card.steps[0]
    const type = cardType(card)
    const n = (seen.get(type) ?? 0) + 1
    seen.set(type, n)
    if (card.steps.length === 1) return { id: card.id, steps: [{ ...head, ordinal: n, key: makeKey(head.type, n) }] }
    const result = card.steps[1]
    const headKey = designInstructionStep(head) ? `DS${makeKey(type, n)}` : makeKey(head.type, n)
    const resultKey = makeKey(result.type, n)
    return {
      id: card.id,
      steps: [
        { ...head, ordinal: n, key: headKey, pair_key: resultKey },
        { ...result, ordinal: n, key: resultKey, pair_key: headKey },
      ],
    }
  })
}

// --- Rows ---------------------------------------------------------------------------------------------

export type WorkPlanRowRole = 'main' | 'result'

/** The identity of one row: `<card id>|main` or `<card id>|result`. */
export const workPlanRowId = (cardId: string, role: WorkPlanRowRole) => `${cardId}|${role}`

export function rowRoleOf(step: Pick<WorkPlanEditStep, 'pair_role'>): WorkPlanRowRole {
  return step.pair_role === 'result' ? 'result' : 'main'
}

export interface WorkPlanRowRef {
  readonly rowId: string
  readonly cardIndex: number
  readonly stepIndex: number
  readonly step: WorkPlanEditStep
  /** 1-based position in the whole plan. */
  readonly no: number
}

/** Every row in plan order. */
export function rowsOf(draft: WorkPlanDraft): WorkPlanRowRef[] {
  const rows: WorkPlanRowRef[] = []
  draft.cards.forEach((card, cardIndex) => {
    card.steps.forEach((step, stepIndex) => {
      rows.push({ rowId: workPlanRowId(card.id, rowRoleOf(step)), cardIndex, stepIndex, step, no: rows.length + 1 })
    })
  })
  return rows
}

export function rowOf(draft: WorkPlanDraft, rowId: string): WorkPlanRowRef | null {
  return rowsOf(draft).find((row) => row.rowId === rowId) ?? null
}

function replaceStep(draft: WorkPlanDraft, row: WorkPlanRowRef, step: WorkPlanEditStep): WorkPlanDraft {
  const cards = draft.cards.map((card, index) =>
    index === row.cardIndex ? { id: card.id, steps: card.steps.map((item, i) => (i === row.stepIndex ? step : item)) } : card,
  )
  return { ...draft, cards, body: { ...draft.body, steps: cards.flatMap((card) => card.steps) } }
}

/** A Step carries something a person set (v0.1 hasValue): its removal by a quantity decrease is confirmed first. */
export function stepHasValue(step: WorkPlanEditStep): boolean {
  if (step.locked) return false
  return !!step.provider_id
    || (step.note ?? '').trim() !== ''
    || (step.review_count ?? 0) !== 0
    || !!step.reviewer_provider_id
    || (step.pre_instruction_text ?? '').trim() !== ''
    || !!step.pre_instruction_attachment
}

/** A result Step (a report) takes no pre-instruction; a locked Step takes nothing. */
export function instructionEligible(step: Pick<WorkPlanEditStep, 'type' | 'pair_role' | 'locked'>): boolean {
  return !step.locked && (step.pair_role !== 'result' || ['D', 'P', 'L', 'DB'].includes(step.type))
}

export function stepHasInstruction(step: WorkPlanEditStep): boolean {
  return instructionEligible(step) && ((step.pre_instruction_text ?? '').trim() !== '' || !!step.pre_instruction_attachment)
}

/**
 * A card's instruction can be omitted without erasing its content, provider or paired report: the instruction Step of
 * an N / T card, and the Step of a D / P / L / DB card, whose pre-instruction is the card's 「설계 지시」 (DS) line.
 */
export function instructionModeEligible(step: Pick<WorkPlanEditStep, 'type' | 'pair_role' | 'locked'>): boolean {
  if (step.locked) return false
  return (step.pair_role === 'instruction' && ['N', 'T'].includes(step.type)) || designInstructionStep(step)
}

/** The card's instruction is omitted (the Step keeps everything; only the execution choice changes). */
export function instructionOmitted(step: WorkPlanEditStep): boolean {
  return instructionModeEligible(step) && step.instruction_mode === 'omit'
}

/**
 * The Step itself is not drawn nor counted: an omitted N / T instruction. A design Step stays, as it is the card's
 * 「설계서」 — only its 「설계 지시」 line goes.
 */
export function stepOmitted(step: WorkPlanEditStep): boolean {
  return step.pair_role === 'instruction' && instructionOmitted(step)
}

export function setInstructionMode(draft: WorkPlanDraft, rowId: string, omitted: boolean): WorkPlanDraft {
  const row = rowOf(draft, rowId)
  if (!row || !instructionModeEligible(row.step)) return draft
  const mode = omitted ? 'omit' : 'use'
  if (row.step.instruction_mode === mode) return draft
  return replaceStep(draft, row, { ...row.step, instruction_mode: mode, origin: 'human' })
}

/** A design card's pre-instruction belongs to its DS document, independently of the design result. */
export function designInstructionStep(step: Pick<WorkPlanEditStep, 'type' | 'pair_role'>): boolean {
  return step.pair_role === 'instruction' && step.type === 'DS'
}

export function blankStep(type: string, pairRole: WorkPlanPairRole): WorkPlanEditStep {
  const locked = WORK_PLAN_LOCKED_TYPES.has(type)
  return {
    key: makeKey(type, 0),
    type,
    ordinal: 0,
    pair_key: null,
    pair_role: pairRole,
    provider_id: null,
    provider_display_name: null,
    note: null,
    review_count: 0,
    reviewer_provider_id: null,
    reviewer_provider_display_name: null,
    pre_instruction_text: null,
    pre_instruction_attachment: null,
    locked,
    locked_reason: locked ? 'server_assembled' : null,
    origin: locked ? 'system' : 'human',
  }
}

// --- Per-Step values and the plan defaults -----------------------------------------------------------------

/** Sets a row's AI (null = unassigned). A locked Step takes none. */
export function setStepProvider(draft: WorkPlanDraft, rowId: string, providerId: string | null, displayName: string | null): WorkPlanDraft {
  const row = rowOf(draft, rowId)
  if (!row || row.step.locked) return draft
  return replaceStep(draft, row, { ...row.step, provider_id: providerId, provider_display_name: providerId ? displayName : null, origin: 'human' })
}

/** Sets a row's one-line note ('' is kept as written; the server stores what it is sent). */
export function setStepNote(draft: WorkPlanDraft, rowId: string, note: string): WorkPlanDraft {
  const row = rowOf(draft, rowId)
  if (!row || row.step.locked) return draft
  return replaceStep(draft, row, { ...row.step, note, origin: 'human' })
}

export function setDefaultProvider(draft: WorkPlanDraft, providerId: string | null): WorkPlanDraft {
  return { ...draft, body: { ...draft.body, defaults: { ...draft.body.defaults, provider_id: providerId } } }
}

export function setDefaultNote(draft: WorkPlanDraft, note: string): WorkPlanDraft {
  return { ...draft, body: { ...draft.body, defaults: { ...draft.body.defaults, note } } }
}

/**
 * [apply to all] (v0.1 applyDefaults): every Step that is not locked takes the default AI (unassigned included) and
 * the default note (null when empty), as a person's value. Review and pre-instruction are left alone.
 */
export function applyDefaults(draft: WorkPlanDraft, displayName: (providerId: string) => string | null): WorkPlanDraft {
  const { provider_id: providerId, note } = draft.body.defaults
  const cards = draft.cards.map((card) => ({
    id: card.id,
    steps: card.steps.map((step) =>
      step.locked
        ? step
        : { ...step, provider_id: providerId, provider_display_name: providerId ? displayName(providerId) : null, note: note || null, origin: 'human' },
    ),
  }))
  return { ...draft, cards, body: { ...draft.body, steps: cards.flatMap((card) => card.steps) } }
}

// --- A row's review (the main window's review popover) ---------------------------------------------

/**
 * Sets a row's review count and reviewer (null = the project's default reviewer at run time), as a person's value.
 * A count of 0 clears the reviewer (the server refuses a reviewer without review — reviewer_not_allowed). A locked Step
 * takes none; the same values give the draft back unchanged. Only this row's review changes.
 */
export function setStepReview(
  draft: WorkPlanDraft,
  rowId: string,
  reviewCount: number,
  reviewerProviderId: string | null,
  displayName: (providerId: string) => string | null,
): WorkPlanDraft {
  const row = rowOf(draft, rowId)
  if (!row || row.step.locked || !Number.isInteger(reviewCount)) return draft
  const reviewer = reviewCount === 0 ? null : reviewerProviderId
  if ((row.step.review_count ?? 0) === reviewCount && (row.step.reviewer_provider_id ?? null) === reviewer) return draft
  return replaceStep(draft, row, {
    ...row.step,
    review_count: reviewCount,
    reviewer_provider_id: reviewer,
    reviewer_provider_display_name: reviewer ? displayName(reviewer) : null,
    origin: 'human',
  })
}

/**
 * The review count picker's options: the server's choices in its order (review_count_choices — 0 none, -1 until
 * approved, n times), then the row's own count when the server no longer offers it (kept so the picker shows it).
 */
export function reviewCountOptions(choices: readonly number[], current: number, label: (count: number) => string): SelectOption[] {
  const counts = choices.includes(current) ? [...choices] : [...choices, current]
  return counts.map((count) => ({ value: String(count), label: label(count) }))
}

// --- The Step window boundary ---------------------------------------------------------------------

/** What the Step window edits of one row: its pre-instruction and attachment (the review is the popover's). */
export interface WorkPlanStepDraft {
  readonly preInstructionText: string | null
  readonly preInstructionAttachment: Readonly<Record<string, unknown>> | null
}

/** The row's current values for the Step window (a copy), or null when the row is gone or locked. */
export function stepDraftOf(draft: WorkPlanDraft, rowId: string): WorkPlanStepDraft | null {
  const row = rowOf(draft, rowId)
  if (!row || row.step.locked) return null
  return {
    preInstructionText: row.step.pre_instruction_text ?? null,
    preInstructionAttachment: row.step.pre_instruction_attachment ? clone(row.step.pre_instruction_attachment) : null,
  }
}

export type WorkPlanStepApply = { readonly status: 'applied'; readonly draft: WorkPlanDraft } | { readonly status: 'gone' | 'locked' | 'not_eligible' }

/**
 * Puts the Step window's values on its row only (no other row changes, and the row's review stays as it is). A result
 * Step takes no pre-instruction; values equal to the row's give the draft back unchanged.
 */
export function applyStepDraft(draft: WorkPlanDraft, rowId: string, values: WorkPlanStepDraft): WorkPlanStepApply {
  const row = rowOf(draft, rowId)
  if (!row) return { status: 'gone' }
  if (row.step.locked) return { status: 'locked' }
  if (!instructionEligible(row.step)) {
    return values.preInstructionText || values.preInstructionAttachment ? { status: 'not_eligible' } : { status: 'applied', draft }
  }
  const sameText = (row.step.pre_instruction_text ?? null) === values.preInstructionText
  const sameFile = JSON.stringify(row.step.pre_instruction_attachment ?? null) === JSON.stringify(values.preInstructionAttachment ?? null)
  if (sameText && sameFile) return { status: 'applied', draft }
  const step: WorkPlanEditStep = {
    ...row.step,
    pre_instruction_text: values.preInstructionText,
    pre_instruction_attachment: values.preInstructionAttachment ? clone(values.preInstructionAttachment) as Record<string, unknown> : null,
    origin: 'human',
  }
  return { status: 'applied', draft: replaceStep(draft, row, step) }
}

/**
 * After a save, the server's body names the new cards (same Steps, same order): the temporary ids are traded for the
 * server's by card position. Returns the old → new row ids of the cards that changed id.
 */
export function savedDraft(before: WorkPlanDraft, saved: WorkPlanEditBody): { draft: WorkPlanDraft; renamed: Map<string, string> } {
  const draft = draftOf(saved)
  const renamed = new Map<string, string>()
  const sameShape = draft.cards.length === before.cards.length
  const cards = draft.cards.map((card, index) => {
    const old = before.cards[index]
    if (!sameShape || !old) return card
    if (old.id !== card.id) {
      for (const role of ['main', 'result'] as const) renamed.set(workPlanRowId(old.id, role), workPlanRowId(card.id, role))
    }
    return card
  })
  return { draft: { ...draft, cards }, renamed }
}
