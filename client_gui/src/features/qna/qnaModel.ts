// the Q&A tab's rules (the earlier implementation row). Pure functions over
// the questions of the target document (`GET /q/{doc_id}`, normalized by `@/features/document`):
// which questions wait for the user, the tab number, the display order, who asked and who answered,
// and whether answering is possible now.
//
// Waiting for the user (D#1 §10.4, fixed here from the response fields): a question an AI asked
// (`asker_kind = 'ai'`) that has no answer yet (`answer_count = 0` and no `answers`). A question a
// person asked waits for the AI or the team, not for the user, and an answered question waits for
// nobody. An unanswered question of an earlier attempt of a card that was started again has `ended` (the server
// decides it, for the notifications too): it waits for nobody either and stands where the answered ones do. The tab
// number counts every other question without an answer, whoever asked it — the lines the list shows as Unanswered —
// and is shown only when it is at least one.
//
// A card's Q&A covers every document of the card and the card's questions on other documents, those of its earlier
// attempts too (`qnaCardDocuments`). The card's "waiting for an answer" state is decided on the server, on its present
// attempt alone.
//
// Operations (D#1 §8.3 rule 0): reading the questions is a query; answering is a change, so it is
// disabled with one reason — ownership conflict, disposed group, AI running (the
// server refuses a person's write with 423 while an AI run owns the group), then an answer in flight.
// Not offered (D#1 §8.4): team handling, resuming after an answer, the AI answer request.
//
// (CH) — a person asks too: the question line at the top of the tab
// registers a question (asker 'human'). Asking is a change with the same reasons as answering, then a
// question already on its way. AI-asked questions are answered by the user as before.
// (CH) — registering and asking an AI are two steps: an open question's
// [AI 답변 요청] asks the chosen AI to answer it (`ai_request`), a change with the same reasons, then a
// request already on its way.
// a question is answered on its document, not on the Graph: a confirmed revision view
// answers, asks and requests as the draft view does. A Flow whose answers stay closed (ownership conflict,
// disposed group) does not show the question line, the answer form or the AI line at all.
// T-B5 — who answered is one of four classes plus unknown:
// a person (by the server's `author_name`), an AI with its recorded provider, an AI with a run id only
// (No linked execution record) and an AI with no run evidence (external/unconfirmed). The list shows the side; the ↗ window adds
// the answer time and the run id when there is one. The item's `responder` is never read for this.
// (B5) — a question is answered after its context is checked: the Inspector list shows and opens
// the questions only; the ↗ window shows the document id, the full question, who asked and when, then the answer form.
// Answering, picking and asking an AI need a body that can be checked (`qnaBodyContext`): the document's card line says
// its body reads (a blank one too: the question itself is then the whole context), and the document is not history (an
// earlier document opened exactly, a superseded one).
// Otherwise they are not offered — the window says why in one line (history: its Read-only badge) — and the questions
// and their answers stay readable. Asking a question is not changed.
import type { QnaReadOnly, QnaTarget } from './qnaTarget'

/** The parts of a question the rules read (the `@/features/document` QaItem). */
export interface QnaItemFacts {
  readonly id: number
  readonly seq: number | null
  readonly title: string | null
  readonly body: string
  readonly askerKind: string
  readonly options: readonly { readonly id: string; readonly label: string }[]
  readonly answerCount: number
  readonly answers: readonly QnaAnswerFacts[]
  /** Unanswered, but the card went on without an answer (a later attempt); absent: no. */
  readonly ended?: boolean
  readonly provider: QnaProviderFacts | null
  /** When the question was registered (`created_at`); the API has no time the question changed. */
  readonly createdAt?: string | null
}

export interface QnaAnswerFacts {
  readonly id: number | null
  readonly body: string
  readonly authorKind: string
  /** The person author's name the server sent (`author_name`); null / absent for an AI or unknown person. */
  readonly authorName?: string | null
  readonly selectedOptionIds: readonly string[]
  readonly provider: QnaProviderFacts | null
  /** When the answer was registered (`created_at`). */
  readonly createdAt?: string | null
}

export interface QnaProviderFacts {
  readonly providerName: string | null
  readonly providerId?: string | null
  readonly runId?: string | null
}

export type QnaOperation = 'read' | 'answer' | 'ask' | 'ai_request'

/** Reading is a query; answering, asking and asking an AI change the server state (D#1 §8.3 rule 0). */
export const QNA_OPERATION_CLASS: Readonly<Record<QnaOperation, 'change' | 'query'>> = {
  read: 'query',
  answer: 'change',
  ask: 'change',
  ai_request: 'change',
}

/** A question has an answer (the counter or the answers the server sent). */
export function qnaAnswered(item: Pick<QnaItemFacts, 'answerCount' | 'answers'>): boolean {
  return item.answerCount > 0 || item.answers.length > 0
}

/** Nobody has to answer the question any more: it has an answer, or its attempt ended without one. */
export function qnaDone(item: Pick<QnaItemFacts, 'answerCount' | 'answers' | 'ended'>): boolean {
  return qnaAnswered(item) || item.ended === true
}

/** A question waits for the user: an AI asked it and nobody answered yet. */
export function qnaWaitingForUser(item: Pick<QnaItemFacts, 'askerKind' | 'answerCount' | 'answers' | 'ended'>): boolean {
  return item.askerKind === 'ai' && !qnaDone(item)
}

/** How many questions still need an answer, whoever asked them; null before the questions are read. */
export function qnaUnansweredCount(items: readonly Pick<QnaItemFacts, 'answerCount' | 'answers' | 'ended'>[] | null): number | null {
  return items === null ? null : items.filter((item) => !qnaDone(item)).length
}

/** The Q&A tab number: the unanswered count when it is at least one; none otherwise (or not read). */
export function qnaTabCount(items: readonly Pick<QnaItemFacts, 'answerCount' | 'answers' | 'ended'>[] | null): number | null {
  const count = qnaUnansweredCount(items)
  return count !== null && count > 0 ? count : null
}

/** Where a question stands: waiting for the user, open (a person asked, no answer), answered (or ended without one). */
export type QnaItemState = 'waiting' | 'open' | 'answered'

export function qnaItemState(item: Pick<QnaItemFacts, 'askerKind' | 'answerCount' | 'answers' | 'ended'>): QnaItemState {
  if (qnaDone(item)) return 'answered'
  return qnaWaitingForUser(item) ? 'waiting' : 'open'
}

const STATE_RANK: Readonly<Record<QnaItemState, number>> = { waiting: 0, open: 1, answered: 2 }

/** Display order: waiting first, then open, then answered; within each, by seq (then id). */
export function qnaSorted<T extends Pick<QnaItemFacts, 'id' | 'seq' | 'askerKind' | 'answerCount' | 'answers' | 'ended'>>(items: readonly T[]): T[] {
  return [...items].sort(
    (a, b) =>
      STATE_RANK[qnaItemState(a)] - STATE_RANK[qnaItemState(b)] ||
      (a.seq ?? Number.MAX_SAFE_INTEGER) - (b.seq ?? Number.MAX_SAFE_INTEGER) ||
      a.id - b.id,
  )
}

/**
 * Who asked or answered: the class, its message key (under
 * `gui.inspector.qna.`) and the key's parameters.
 *   human           a person — `side.human_named` with the server's `author_name`, else `side.human`
 *   ai_named        an AI whose provider name (or id) the server recorded
 *   ai_run_only     an AI whose run id is recorded but not its provider (No linked execution record)
 *   ai_no_evidence  an AI with no run evidence at all (No execution information — external/unconfirmed)
 *   unknown         any other author kind
 */
export type QnaSideClass = 'human' | 'ai_named' | 'ai_run_only' | 'ai_no_evidence' | 'unknown'

export interface QnaSide {
  readonly kind: 'ai' | 'human' | 'unknown'
  readonly sideClass: QnaSideClass
  readonly key: string
  readonly params: Readonly<Record<string, string>>
}

/**
 * The side of an asker / author kind (L0005 2.18 `qna_side`): only the answer's own `author_provider`
 * is read — never the item's `responder` — and a provider name is never guessed.
 */
export function qnaSide(kind: string, provider: QnaProviderFacts | null, authorName: string | null = null): QnaSide {
  if (kind === 'human') {
    return authorName
      ? { kind: 'human', sideClass: 'human', key: 'side.human_named', params: { name: authorName } }
      : { kind: 'human', sideClass: 'human', key: 'side.human', params: {} }
  }
  if (kind === 'ai') {
    const name = provider?.providerName || provider?.providerId || null
    if (name) return { kind: 'ai', sideClass: 'ai_named', key: 'side.ai_named', params: { name } }
    if (provider?.runId) return { kind: 'ai', sideClass: 'ai_run_only', key: 'side.ai_run_only', params: {} }
    return { kind: 'ai', sideClass: 'ai_no_evidence', key: 'side.ai_no_evidence', params: {} }
  }
  return { kind: 'unknown', sideClass: 'unknown', key: 'side.unknown', params: { kind } }
}

/**
 * What the answer's detail (the ↗ window) shows beside who answered (P0006 §5.2): when it was
 * answered, and the AI run id when the server recorded one. The list shows the side only.
 */
export interface QnaAnswerDetail {
  readonly answeredAt: string | null
  readonly runId: string | null
}

export function qnaAnswerDetail(answer: Pick<QnaAnswerFacts, 'authorKind' | 'provider' | 'createdAt'>): QnaAnswerDetail {
  return {
    answeredAt: answer.createdAt ?? null,
    runId: answer.authorKind === 'ai' ? answer.provider?.runId ?? null : null,
  }
}

export interface QnaAnswerView {
  readonly key: string
  readonly body: string
  readonly side: QnaSide
  /** Labels of the options this answer picked. */
  readonly picked: readonly string[]
  readonly detail: QnaAnswerDetail
}

export interface QnaItemView {
  readonly id: number
  readonly seq: number | null
  readonly title: string | null
  readonly body: string
  readonly state: QnaItemState
  readonly asker: QnaSide
  readonly options: readonly { readonly id: string; readonly label: string }[]
  readonly answers: readonly QnaAnswerView[]
  /** An answer form is offered (the question still needs an answer). */
  readonly answerable: boolean
  /** when the question was registered, or null. */
  readonly createdAt: string | null
  /** the document the question belongs to (the read's doc_id, the full id), or null. */
  readonly docId: string | null
}

export function qnaItemView(item: QnaItemFacts, docId: string | null = null): QnaItemView {
  const labels = new Map(item.options.map((option) => [option.id, option.label]))
  const state = qnaItemState(item)
  return {
    id: item.id,
    seq: item.seq,
    title: item.title,
    body: item.body,
    state,
    asker: qnaSide(item.askerKind, item.provider),
    options: item.options,
    answers: item.answers.map((answer, index) => ({
      key: answer.id === null ? `i${index}` : `a${answer.id}`,
      body: answer.body,
      side: qnaSide(answer.authorKind, answer.provider, answer.authorName ?? null),
      picked: answer.selectedOptionIds.flatMap((id) => labels.get(id) ?? []),
      detail: qnaAnswerDetail(answer),
    })),
    answerable: state !== 'answered',
    createdAt: item.createdAt ?? null,
    docId,
  }
}

/** The tab's list: every question of the document `docId` in display order. */
export function qnaView(items: readonly QnaItemFacts[], docId: string | null = null): QnaItemView[] {
  return qnaSorted(items).map((item) => qnaItemView(item, docId))
}

/** One document whose questions a card's Q&A shows. */
export interface QnaCardDocument {
  readonly docId: string
  readonly docType: string | null
  /** Message key (under `gui.inspector.qna.`) of the document's short name on a question. */
  readonly nameKey: string
  /** The questions shown; null: every question of the document. */
  readonly itemIds: ReadonlySet<number> | null
}

const SLOT_NAMES: ReadonlySet<string> = new Set(['requirement', 'delegation', 'plan', 'deploy', 'instruction', 'scenario', 'report'])

const TYPE_NAMES: Readonly<Record<string, string>> = {
  R: 'requirement', B: 'requirement',
  N: 'instruction', T: 'instruction', T2: 'instruction', DS: 'instruction',
  NR: 'report', TR: 'report', TR2: 'report', TSR: 'report',
  D: 'design', P: 'design', L: 'design', DB: 'design',
  TS: 'scenario', WP: 'plan',
}

/** The document's short name: by its place on the card, else by its type. */
export function qnaDocumentNameKey(slot: string | null | undefined, docType: string | null | undefined): string {
  if (slot === 'brief') return 'doc_name.instruction'
  if (slot && SLOT_NAMES.has(slot)) return `doc_name.${slot}`
  return `doc_name.${TYPE_NAMES[docType?.trim().toUpperCase() ?? ''] ?? 'other'}`
}

/**
 * The documents a card's Q&A reads: the card's own (its lines in their order, the target's and the run's when no line
 * holds them) with every question, then the other documents that hold questions of the card (its AI asked there, or an
 * earlier attempt left the document behind) with those questions only. None for a target without a document.
 */
export function qnaCardDocuments(target: QnaTarget | null): QnaCardDocument[] {
  if (!target?.docId) return []
  const own = new Map<string, QnaCardDocument>()
  const add = (docId: string | null | undefined, docType: string | null, slot: string | null) => {
    if (docId && !own.has(docId)) own.set(docId, { docId, docType, nameKey: qnaDocumentNameKey(slot, docType), itemIds: null })
  }
  for (const line of target.cardDocuments) add(line.docId, line.docType, line.slot ?? null)
  add(target.docId, target.docType ?? null, null)
  add(target.nodeRun?.instructionDocId, null, 'instruction')
  add(target.nodeRun?.resultDocId, null, 'report')
  const others = new Map<string, { docType: string | null; itemIds: Set<number> }>()
  for (const { docId, docType, itemId } of target.nodeRun?.raisedQuestions ?? []) {
    if (own.has(docId)) continue
    const other = others.get(docId) ?? { docType, itemIds: new Set<number>() }
    other.itemIds.add(itemId)
    others.set(docId, other)
  }
  return [
    ...own.values(),
    ...[...others].map(([docId, { docType, itemIds }]) => ({ docId, docType, nameKey: qnaDocumentNameKey(null, docType), itemIds })),
  ]
}

/**
 * The earlier documents of a start card whose kind was changed (`predecessors`, the nearest first), with every question:
 * a kind change leaves the questions and their answers on them. A document the card already covers (`present`) is not
 * listed again.
 */
export function qnaEarlierDocuments(predecessors: readonly string[], present: readonly QnaCardDocument[]): QnaCardDocument[] {
  return predecessors
    .filter((docId) => !present.some((document) => document.docId === docId))
    .map((docId) => ({ docId, docType: null, nameKey: qnaDocumentNameKey('requirement', null), itemIds: null }))
}

/** The questions of `items` the card's Q&A shows for the document. */
export function qnaCardItems<T extends Pick<QnaItemFacts, 'id'>>(document: QnaCardDocument, items: readonly T[]): readonly T[] {
  const { itemIds } = document
  return itemIds === null ? items : items.filter((item) => itemIds.has(item.id))
}

/** The card's list: by state as `qnaSorted`, then by document in the card's order, then by seq (then id). */
export function qnaCardSorted(items: readonly QnaItemView[], documents: readonly QnaCardDocument[]): QnaItemView[] {
  const place = new Map(documents.map((document, index) => [document.docId, index]))
  const placeOf = (item: QnaItemView) => place.get(item.docId ?? '') ?? documents.length
  return [...items].sort(
    (a, b) =>
      STATE_RANK[a.state] - STATE_RANK[b.state] ||
      placeOf(a) - placeOf(b) ||
      (a.seq ?? Number.MAX_SAFE_INTEGER) - (b.seq ?? Number.MAX_SAFE_INTEGER) ||
      a.id - b.id,
  )
}

/**
 * (B5): whether the body of the questions' document can be checked before answering.
 *   readable     the document's card line says it has a body, or that its body was read and is blank
 *   unreadable   the body read failed (the line's `body_state`, the slot rows' rule — judged by the caller)
 *   unconfirmed  not known to read: no document, no card line of the document, no body without a word on its read, or
 *                not sent; or not known whether a later document supersedes it (the document read not back, or failed)
 *   history an earlier document read as history (exact window), or one a later document superseded
 */
export type QnaBodyContext = 'readable' | 'unreadable' | 'unconfirmed' | 'history'

/** The body facts of a card line (the Canvas `card_documents` line the slot rows read). */
export interface QnaBodyLine {
  readonly docId: string | null
  readonly docType: string | null
  readonly hasBody?: boolean
  /** The server read the line's body, blank or not (`body_state` is `readable`); absent: it did not say. */
  readonly readable?: boolean
  /** The line's body read failed (`body_state` the slot rows warn on: features/document cardLineWarns). */
  readonly unreadable: boolean
}

/**
 * Line types that always have a body (the slot rows' SLOT_ALWAYS_FILLED_TYPES, parts/slotStateView.ts: M); a
 * model imports no part, so it keeps its own copy.
 */
export const QNA_ALWAYS_BODY_TYPES: readonly string[] = ['M']

export interface QnaBodyFacts {
  readonly docId: string | null
  /** The target card's lines; the one holding `docId` decides. */
  readonly lines: readonly QnaBodyLine[]
  /** The questions are read as history. */
  readonly history?: boolean
  /**
   * The document read says a later document supersedes it (`superseded_by`); null: not known — the read is not back or
   * failed — so the document is not confirmed current (unconfirmed). Absent: no such condition.
   */
  readonly superseded?: boolean | null
}

export function qnaBodyContext(facts: QnaBodyFacts): QnaBodyContext {
  if (facts.history || facts.superseded === true) return 'history'
  const line = facts.docId ? facts.lines.find((candidate) => candidate.docId === facts.docId) : undefined
  if (!line) return 'unconfirmed'
  if (line.unreadable) return 'unreadable'
  // A blank line is answered on once its body was read; without that word, or a body flag, nothing is known. M always has one.
  if (line.hasBody !== true && line.readable !== true && !QNA_ALWAYS_BODY_TYPES.includes(line.docType?.trim().toUpperCase() ?? '')) return 'unconfirmed'
  // A body that reads, of a document not yet known not to be superseded, is not confirmed current.
  return facts.superseded === null ? 'unconfirmed' : 'readable'
}

const BODY_BLOCK_REASONS: Readonly<Record<Exclude<QnaBodyContext, 'readable'>, string>> = {
  unreadable: 'reason.body_unreadable',
  unconfirmed: 'reason.body_unconfirmed',
  history: 'reason.history',
}

/** Why answering and asking an AI are not offered for the body context, or null (a readable body, or none given). */
export function qnaBodyBlockReason(context: QnaBodyContext | undefined): string | null {
  return context === undefined || context === 'readable' ? null : BODY_BLOCK_REASONS[context]
}

export interface QnaInput {
  readonly readOnly: QnaReadOnly
  readonly groupDisposed: boolean
  /** An AI run owns the Flow's group. */
  readonly aiRunning: boolean
  /** An answer is waiting for the server. */
  readonly busy: boolean
  /** A question is waiting for the server. */
  readonly asking?: boolean
  /** An AI answer request is waiting for the server. */
  readonly requesting?: boolean
  /** the body context (qnaBodyContext); absent = no body condition (useQna always gives it). */
  readonly body?: QnaBodyContext
}

export interface QnaAvailabilityItem {
  readonly visible: boolean
  readonly enabled: boolean
  /** Message key (under `gui.inspector.qna.`) of why it is disabled, or null. */
  readonly reason: string | null
}

export type QnaAvailability = Readonly<Record<QnaOperation, QnaAvailabilityItem>>

/** Why answering is disabled: one reason, in the order of D#1 §8.3 rule 6-1. */
export function qnaDisabledReason(input: QnaInput): string | null {
  if (input.readOnly === 'archived') return 'reason.read_only_archived'
  if (input.readOnly === 'conflict') return 'reason.read_only_conflict'
  if (input.groupDisposed) return 'reason.disposed'
  if (input.aiRunning) return 'reason.ai_running'
  if (input.busy) return 'reason.busy'
  return null
}

/**
 * Why asking is disabled, as a key under `ask_reason.` (worded for a question): the answering reasons
 * up to the AI run, then a question on its way, then an answer on its way.
 */
export function qnaAskDisabledReason(input: QnaInput): string | null {
  const reason = qnaDisabledReason({ ...input, busy: false })
  if (reason !== null) return reason.replace(/^reason\./, 'ask_reason.')
  if (input.asking) return 'ask_reason.asking'
  return input.busy ? 'ask_reason.busy' : null
}

/**
 * Why asking an AI to answer is disabled, as a key under `ai_reason.`: the answering reasons up to the
 * AI run, then a request on its way, then a question on its way, then an answer on its way.
 */
export function qnaAiDisabledReason(input: QnaInput): string | null {
  const reason = qnaDisabledReason({ ...input, busy: false })
  if (reason !== null) return reason.replace(/^reason\./, 'ai_reason.')
  if (input.requesting) return 'ai_reason.requesting'
  if (input.asking) return 'ai_reason.asking'
  return input.busy ? 'ai_reason.busy' : null
}

/**
 * Reading is always possible; answering, asking and asking an AI are offered in every ownership (a
 * document feature, D#1 §8.3 rules 2-4) and disabled with the first reason that holds. 0063: they are not
 * shown at all while the Flow's answers stay closed (ownership conflict, disposed group).
 * nor are answering and asking an AI while the body cannot be checked — not shown, with the body
 * reason (qnaBodyLine); asking a question stays as it is.
 */
export function qnaAvailability(input: QnaInput): QnaAvailability {
  const reason = qnaDisabledReason(input)
  const ask = qnaAskDisabledReason(input)
  const ai = qnaAiDisabledReason(input)
  const shown = input.readOnly !== 'conflict' && !input.groupDisposed
  const body = shown ? qnaBodyBlockReason(input.body) : null
  return {
    read: { visible: true, enabled: true, reason: null },
    answer: body ? { visible: false, enabled: false, reason: body } : { visible: shown, enabled: reason === null, reason },
    ask: { visible: shown, enabled: ask === null, reason: ask },
    ai_request: body ? { visible: false, enabled: false, reason: body } : { visible: shown, enabled: ai === null, reason: ai },
  }
}

/** the one line the ↗ window shows instead of the form (the body cannot be checked), or null. */
export function qnaBodyLine(availability: QnaAvailability): string | null {
  const reason = availability.answer.reason
  return reason === 'reason.body_unreadable' || reason === 'reason.body_unconfirmed' ? reason : null
}

/** A question may be sent: text that is not only blanks. */
export function qnaAskReady(body: string): boolean {
  return body.trim() !== ''
}

/**
 * An answer may be sent: prose that is not only blanks, or one picked option of the question (the
 * server stores a pick alone with the option's label as the body).
 */
export function qnaAnswerReady(item: Pick<QnaItemFacts, 'options'>, body: string, picked: readonly string[]): boolean {
  if (picked.length > 1) return false
  if (picked.length === 1 && !item.options.some((option) => option.id === picked[0])) return false
  return body.trim() !== '' || picked.length === 1
}

/** Kinds of a refused call or a failed read (the `@/features/document` qaErrorOf kinds). */
export type QnaFailureKind = 'running' | 'no_provider' | 'disposed' | 'forbidden' | 'not_found' | 'invalid' | 'network' | 'other'

/** Message key of a refused answer; the questions are read again after it is shown. */
export function qnaFailureKey(kind: QnaFailureKind): string {
  return `failure.${kind}`
}

/** Message key of a refused question (nothing stored). */
export function qnaAskFailureKey(kind: QnaFailureKind): string {
  return kind === 'no_provider' ? 'ask_failure.other' : `ask_failure.${kind}`
}

/** Message key of a refused AI answer request (the question stays without an answer). */
export function qnaAiFailureKey(kind: QnaFailureKind): string {
  return kind === 'invalid' || kind === 'other' ? 'ai_failure.other' : `ai_failure.${kind}`
}

/** Message key of a failed read of the questions. */
export function qnaErrorKey(kind: QnaFailureKind): string {
  return kind === 'forbidden' || kind === 'not_found' || kind === 'network' ? `error.${kind}` : 'error.other'
}
