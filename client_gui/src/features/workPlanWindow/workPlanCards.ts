import {
  WORK_PLAN_COUNT_MAX,
  WORK_PLAN_COUNT_MIN,
  WORK_PLAN_PAIR,
  WORK_PLAN_SET_TYPES,
  WORK_PLAN_SHEET_TYPES,
  blankStep,
  cardType,
  rowsOf,
  rowRoleOf,
  stepHasValue,
  stepOmitted,
  tempCardId,
  typeShown,
  withCards,
  workPlanRowId,
  type WorkPlanCard,
  type WorkPlanDraft,
  type WorkPlanEditBody,
  type WorkPlanEditStep,
  type WorkPlanRowRef,
} from './workPlanDraft'

// --- Quantities ---------------------------------------------------------------------------------------

export interface WorkPlanQuantityBox {
  readonly type: string
  readonly unit: 'sheet' | 'set'
  readonly count: number
}

/** The plan's unit of a type: the server's fixed one for a known type, else what the body says. */
export function unitOf(body: WorkPlanEditBody, type: string): 'sheet' | 'set' {
  if (WORK_PLAN_SET_TYPES.includes(type)) return 'set'
  if (WORK_PLAN_SHEET_TYPES.includes(type)) return 'sheet'
  return body.quantities[type]?.unit === 'set' ? 'set' : 'sheet'
}

/**
 * The boxes shown: the body's counted types in its order, then the known types it does not count yet (0) — without
 * the hidden types, whose quantities stay in the body as they are.
 */
export function quantityBoxes(body: WorkPlanEditBody): WorkPlanQuantityBox[] {
  const order = [...body.counted_types]
  for (const type of [...WORK_PLAN_SHEET_TYPES, ...WORK_PLAN_SET_TYPES]) if (!order.includes(type)) order.push(type)
  return order.filter(typeShown).map((type) => ({ type, unit: unitOf(body, type), count: body.quantities[type]?.count ?? 0 }))
}

export interface WorkPlanQuantityPlan {
  /** ok: apply it; unchanged: nothing to do; blocked_started: only started cards are left to remove. */
  readonly status: 'ok' | 'unchanged' | 'blocked_started' | 'unsupported'
  readonly count: number
  /** Steps with values the change removes (a confirmation first when > 0). */
  readonly valueSteps: number
}

function cardStarted(card: WorkPlanCard, started: ReadonlySet<string>): boolean {
  return started.has(card.id)
}

function removalFor(draft: WorkPlanDraft, type: string, count: number, started: ReadonlySet<string>): WorkPlanCard[] | null {
  const ofType = draft.cards.filter((card) => cardType(card) === type)
  if (count >= ofType.length) return []
  const removable = ofType.filter((card) => !cardStarted(card, started))
  const need = ofType.length - count
  if (removable.length < need) return null
  return removable.slice(removable.length - need)
}

/** What setting the type's quantity to `next` would do (clamped to 0..20), before it is done. */
export function planQuantity(draft: WorkPlanDraft, type: string, next: number, started: ReadonlySet<string>): WorkPlanQuantityPlan {
  const count = Math.max(WORK_PLAN_COUNT_MIN, Math.min(WORK_PLAN_COUNT_MAX, Math.trunc(next)))
  const current = draft.body.quantities[type]?.count ?? 0
  if (count === current) return { status: 'unchanged', count, valueSteps: 0 }
  if (unitOf(draft.body, type) === 'set' && !WORK_PLAN_PAIR[type]) return { status: 'unsupported', count, valueSteps: 0 }
  const removed = removalFor(draft, type, count, started)
  if (removed === null) return { status: 'blocked_started', count, valueSteps: 0 }
  return { status: 'ok', count, valueSteps: removed.flatMap((card) => card.steps).filter(stepHasValue).length }
}

/** A new card of the type: no card_id (the server assigns one on save) and no AI — never a default filled in. */
function newCard(body: WorkPlanEditBody, type: string): WorkPlanCard {
  if (body.card_stage_model === 'paired' && ['D', 'P', 'L', 'DB'].includes(type)) {
    return { id: tempCardId(), steps: [blankStep('DS', 'instruction'), blankStep(type, 'result')] }
  }
  if (unitOf(body, type) === 'sheet') return { id: tempCardId(), steps: [blankStep(type, 'single')] }
  return { id: tempCardId(), steps: [blankStep(type, 'instruction'), blankStep(WORK_PLAN_PAIR[type], 'result')] }
}

/**
 * Sets the type's quantity (v0.1 setQuantity, the earlier implementation): only that type's cards change and the order a person made
 * stays. Growing brings back the cards removed in this session first (their id and values, at their place but never in
 * front of a started card), then appends new cards at the end; shrinking removes the type's last cards that have not
 * started. A type the body does not count yet joins counted_types / quantities. Call planQuantity first.
 */
export function applyQuantity(draft: WorkPlanDraft, type: string, next: number, started: ReadonlySet<string>): WorkPlanDraft {
  const plan = planQuantity(draft, type, next, started)
  if (plan.status !== 'ok') return draft
  const count = plan.count
  const removedNow = removalFor(draft, type, count, started) ?? []
  let cards = [...draft.cards]
  const stack = [...(draft.removed[type] ?? [])]
  for (const card of [...removedNow].reverse()) {
    const index = cards.findIndex((item) => item.id === card.id)
    stack.push({ card, index })
    cards.splice(index, 1)
  }
  const lastStarted = () => {
    for (let i = cards.length - 1; i >= 0; i--) if (cardStarted(cards[i], started)) return i
    return -1
  }
  let have = cards.filter((card) => cardType(card) === type).length
  while (have < count) {
    const restored = stack.pop()
    if (restored) cards.splice(Math.max(lastStarted() + 1, Math.min(restored.index, cards.length)), 0, restored.card)
    else cards.push(newCard(draft.body, type))
    have += 1
  }
  const body = { ...draft.body }
  if (!body.counted_types.includes(type)) body.counted_types = [...body.counted_types, type]
  body.quantities = { ...body.quantities, [type]: { unit: unitOf(draft.body, type), count } }
  return withCards(draft, cards, { body, removed: { ...draft.removed, [type]: stack } })
}

// --- Card moves ---------------------------------------------------------------------

/** Index of the last started card, or -1: nothing may be placed at or before it. */
export function lastStartedIndex(cards: readonly WorkPlanCard[], started: ReadonlySet<string>): number {
  for (let i = cards.length - 1; i >= 0; i--) if (cardStarted(cards[i], started)) return i
  return -1
}

export type WorkPlanMoveResult = { readonly status: 'moved'; readonly draft: WorkPlanDraft } | { readonly status: 'started' | 'before_started' | 'unchanged' }

/** Moves the card at `from` so it lands at index `to` of the list without it. */
export function moveCard(draft: WorkPlanDraft, from: number, to: number, started: ReadonlySet<string>): WorkPlanMoveResult {
  const moving = draft.cards[from]
  if (!moving) return { status: 'unchanged' }
  if (cardStarted(moving, started)) return { status: 'started' }
  const rest = draft.cards.filter((_, index) => index !== from)
  const target = Math.max(0, Math.min(rest.length, to))
  if (target <= lastStartedIndex(rest, started)) return { status: 'before_started' }
  if (target === from) return { status: 'unchanged' }
  rest.splice(target, 0, moving)
  return { status: 'moved', draft: withCards(draft, rest) }
}

/** The ▲ (-1) / ▼ (+1) of a card can be pressed. */
export function canMoveCardBy(draft: WorkPlanDraft, index: number, delta: number, started: ReadonlySet<string>): boolean {
  const card = draft.cards[index]
  const to = index + delta
  if (!card || cardStarted(card, started) || to < 0 || to >= draft.cards.length) return false
  const rest = draft.cards.filter((_, i) => i !== index)
  return to > lastStartedIndex(rest, started)
}

// --- The shown cards ------------------------------------------------------------------------------

/** The window draws this card (its head Step's type is not hidden). */
export function cardShown(card: WorkPlanCard): boolean {
  return typeShown(cardType(card))
}

/** A card the window draws: `index` is its place in draft.cards, `position` its place among the shown cards. */
export interface WorkPlanShownCard {
  readonly card: WorkPlanCard
  readonly index: number
  readonly position: number
  /** Its rows; `no` counts the shown rows only (1-based). */
  readonly rows: readonly WorkPlanRowRef[]
}

/** The shown cards in plan order with their rows numbered among the shown rows. */
export function shownCardsOf(draft: WorkPlanDraft): WorkPlanShownCard[] {
  const out: WorkPlanShownCard[] = []
  let no = 0
  draft.cards.forEach((card, index) => {
    if (!cardShown(card)) return
    const rows = card.steps.flatMap((step, stepIndex) => {
      if (stepOmitted(step)) return []
      no += 1
      return { rowId: workPlanRowId(card.id, rowRoleOf(step)), cardIndex: index, stepIndex, step, no }
    })
    out.push({ card, index, position: out.length, rows })
  })
  return out
}

/** Row ids the window does not draw: the rows of hidden cards and omitted instructions. */
export function hiddenRowIds(draft: WorkPlanDraft): Set<string> {
  return new Set(rowsOf(draft).filter((row) => !cardShown(draft.cards[row.cardIndex]) || stepOmitted(row.step)).map((row) => row.rowId))
}

/** A Step key (a server finding's) names a Step the window draws; an unknown key is judged by its type when given. */
export function stepKeyShown(draft: WorkPlanDraft, key: string, type: string | null = null): boolean {
  const row = rowsOf(draft).find((item) => item.step.key === key)
  if (row) return cardShown(draft.cards[row.cardIndex])
  return type === null || typeShown(type)
}

/**
 * Started cards stay pinned: the moved card lands after every other started card, and no other card changes sides
 * with a started one (that can only happen around a hidden card, which keeps its slot while the shown cards shift).
 */
function keepsStarted(before: readonly WorkPlanCard[], after: readonly WorkPlanCard[], moving: WorkPlanCard, started: ReadonlySet<string>): boolean {
  const rest = after.filter((card) => card !== moving)
  if (after.indexOf(moving) <= lastStartedIndex(rest, started)) return false
  const was = new Map(before.map((card, index) => [card, index]))
  const now = new Map(after.map((card, index) => [card, index]))
  for (const pinned of after) {
    if (!cardStarted(pinned, started)) continue
    for (const card of after) {
      if (card === pinned || card === moving) continue
      if ((was.get(pinned)! < was.get(card)!) !== (now.get(pinned)! < now.get(card)!)) return false
    }
  }
  return true
}

type ShownMovePlan = { readonly status: 'moved'; readonly cards: WorkPlanCard[] } | { readonly status: 'started' | 'before_started' | 'unchanged' }

function planShownMove(draft: WorkPlanDraft, from: number, to: number, started: ReadonlySet<string>): ShownMovePlan {
  const slots = draftShownSlots(draft)
  const slot = slots[from]
  if (slot === undefined) return { status: 'unchanged' }
  const moving = draft.cards[slot]
  if (cardStarted(moving, started)) return { status: 'started' }
  const order = slots.filter((_, position) => position !== from).map((index) => draft.cards[index])
  const target = Math.max(0, Math.min(order.length, to))
  order.splice(target, 0, moving)
  const cards = [...draft.cards]
  slots.forEach((index, position) => {
    cards[index] = order[position]
  })
  if (!keepsStarted(draft.cards, cards, moving, started)) return { status: 'before_started' }
  if (target === from) return { status: 'unchanged' }
  return { status: 'moved', cards }
}

/** draft.cards indexes of the shown cards in order: the slots the shown cards fill. */
function draftShownSlots(draft: WorkPlanDraft): number[] {
  return draft.cards.flatMap((card, index) => (cardShown(card) ? [index] : []))
}

/**
 * Moves the shown card at shown position `from` so it lands at shown position `to` of the shown list without it
 * (the screen's indexes). The shown cards are put back into the slots the shown cards held, so every hidden card keeps
 * its place in draft.cards — and, its type's order unchanged, its key. With no hidden card this is moveCard.
 */
export function moveShownCard(draft: WorkPlanDraft, from: number, to: number, started: ReadonlySet<string>): WorkPlanMoveResult {
  const plan = planShownMove(draft, from, to, started)
  return plan.status === 'moved' ? { status: 'moved', draft: withCards(draft, plan.cards) } : plan
}

/** The ▲ (-1) / ▼ (+1) of the shown card at shown position `position` can be pressed. */
export function canMoveShownCardBy(draft: WorkPlanDraft, position: number, delta: number, started: ReadonlySet<string>): boolean {
  const to = position + delta
  const count = draftShownSlots(draft).length
  if (position < 0 || position >= count || to < 0 || to >= count) return false
  return planShownMove(draft, position, to, started).status === 'moved'
}

// --- Summary ---------------------------------------------------------------------------------------------

const unassigned = (step: WorkPlanEditStep) => !step.locked && !stepOmitted(step) && !step.provider_id

/** Steps that are not locked and have no AI (the server's unassigned_step_count; hidden types included). */
export function unassignedSteps(draft: WorkPlanDraft): number {
  return draft.cards.flatMap((card) => card.steps).filter(unassigned).length
}

/** unassignedSteps split by what the window draws: the shown Steps, and the hidden ones. */
export function unassignedByShown(draft: WorkPlanDraft): { shown: number; hidden: number } {
  let shown = 0
  let hidden = 0
  for (const card of draft.cards) {
    const n = card.steps.filter(unassigned).length
    if (cardShown(card)) shown += n
    else hidden += n
  }
  return { shown, hidden }
}

/**
 * The summary line in what the window draws: the hidden types' sheets / sets and Steps are not counted.
 * The body (quantities, counted_types, Steps) is not changed by this.
 */
export function totalsOf(draft: WorkPlanDraft): { designSheets: number; workSets: number; steps: number } {
  let designSheets = 0
  let workSets = 0
  for (const type of draft.body.counted_types) {
    const box = draft.body.quantities[type]
    if (!box || !typeShown(type)) continue
    if (unitOf(draft.body, type) === 'set') workSets += box.count
    else designSheets += box.count
  }
  return { designSheets, workSets, steps: draft.cards.filter(cardShown).reduce((sum, card) => sum + card.steps.filter((step) => !stepOmitted(step)).length, 0) }
}
