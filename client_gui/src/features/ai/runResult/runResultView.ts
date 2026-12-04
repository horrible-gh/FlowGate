import type { FlowCommandMessage, FlowCommandNode, FlowCommandRefusalCause, FlowCommandResult, FlowCommandRoleUse } from '@/features/project'

// what the run result windows say, built from the server's command result in the current
// language (`t`, `te`: vue-i18n). No fixed sentence: every line is the command's own state, scope, cards and counts.

export type Translate = (key: string, values?: Record<string, unknown>) => string
export type HasKey = (key: string) => boolean

const k = (key: string) => `gui.runResult.${key}`

/** A key's words when the catalog has them, else the raw value (a code the screen does not know yet). */
function word(t: Translate, te: HasKey, key: string, raw: string): string {
  return te(k(key)) ? t(k(key)) : raw
}

export function heldCount(result: FlowCommandResult): number {
  const keys = new Set(result.nodes.filter(isHeldNode).map(node => node.nodeKey))
  for (const item of result.blocking) if (item.reason === 'review_not_passed:review_verdict_hold' || item.reason === 'review_verdict_hold') keys.add(item.nodeKey)
  return keys.size
}

export function isReviewHold(result: FlowCommandResult): boolean {
  return result.state === 'waiting' && heldCount(result) > 0
}

export function stateLabel(t: Translate, te: HasKey, result: FlowCommandResult): string {
  if (isReviewHold(result)) return t(k('review_hold'))
  return word(t, te, `state.${result.state}`, result.state)
}

export function scopeLabel(t: Translate, result: FlowCommandResult): string {
  return t(k(`scope.${result.scope}`))
}

export function nextLabel(t: Translate, te: HasKey, result: FlowCommandResult): string {
  if (isReviewHold(result) && result.nextState === 'needs_intervention') return t(k('next_review_hold'))
  const next = result.nextState ?? ''
  return next ? word(t, te, `next.${next}`, next) : '—'
}

/**
 * flowgate.chat.0017 CH0002: "첨부 승인 대기 n건" for the AI attachment requests still waiting (this run's, with the
 * Flow's total when more wait there); empty when none wait or the server could not tell.
 */
export function attachmentPendingLine(t: Translate, result: FlowCommandResult | null): string {
  const counts = result?.attachmentRequests
  if (!counts || (counts.pending <= 0 && counts.flowPending <= 0)) return ''
  const line = t('gui.attachment_request.run_result_pending', { n: counts.pending > 0 ? counts.pending : counts.flowPending })
  return counts.pending > 0 && counts.flowPending > counts.pending
    ? `${line} ${t('gui.attachment_request.run_result_flow_total', { n: counts.flowPending })}`
    : line
}

/** A card that waits because its review was held (shown orange, never as a failure). */
export function isHeldNode(node: FlowCommandNode): boolean {
  return node.outcome === 'waiting' && node.reason === 'review_hold'
}

export function countsLabel(result: FlowCommandResult): string {
  return `${result.counts.done} / ${result.counts.failed}`
}

/**
 * F138 v3 (C1/C2/C7): a stage failure that was the AI start refused at its gate (`start_refused:*`) is worded as
 * "AI를 시작하지 못했습니다" (`failure.start_failed`) wherever it is shown; any other stage failure keeps its own words.
 */
export function isStartRefusal(code: string | null | undefined, detail: string | null | undefined): boolean {
  return code === 'stage_failed' && !!detail && detail.startsWith('start_refused:')
}

const failureCode = (code: string, detail: string | null | undefined) => (isStartRefusal(code, detail) ? 'start_failed' : code)

/**
 * F138 v3 (C1/C10): the failure as its one line tells it — a refused AI start worded as `start_failed`, and a refused
 * start or an unusable card AI without its detail: their codes are in the cause box and [상세], never on that line (a
 * record with no reason told neither).
 */
function lineFailure(failure: FlowCommandResult['failure']): FlowCommandResult['failure'] {
  if (!failure) return failure
  const quiet = isStartRefusal(failure.code, failure.detail) || failure.code === 'ai_unavailable'
  return { ...failure, code: failureCode(failure.code, failure.detail), detail: quiet ? null : failure.detail }
}

/** F138 v3 (C7): an event's failure as [상세] tells it — a refused AI start worded as `start_failed`, its detail (the code) kept. */
function eventFailure(message: FlowCommandMessage): FlowCommandMessage {
  return message.error && message.code ? { ...message, code: failureCode(message.code, message.detail) } : message
}

/** One card of the command in a short line: its title and outcome (with why it waits or failed). */
export function nodeLine(t: Translate, te: HasKey, node: FlowCommandNode): string {
  if (isHeldNode(node)) return `${node.title ?? node.nodeKey} · ${t(k('review_hold'))}`
  const outcome = word(t, te, `outcome.${node.outcome}`, node.outcome)
  const why = node.reason
    ? (node.outcome === 'failed'
      ? word(t, te, `failure.${failureCode(node.reason, node.detail)}`, node.reason)
      : word(t, te, `wait.${node.reason}`, node.reason))
    : ''
  return `${node.title ?? node.nodeKey} · ${outcome}${why ? ` (${why})` : ''}`
}

/** The steps / branches the command processed, at most `limit` lines and how many more. */
export function stepLines(t: Translate, te: HasKey, result: FlowCommandResult, limit = 5): { lines: string[]; more: number } {
  const lines = result.nodes.map((node) => nodeLine(t, te, node))
  return { lines: lines.slice(0, limit), more: Math.max(0, lines.length - limit) }
}

/** F134: a failure detail in words — a review that ended without passing (`review_not_passed:<stop>`, or the stop
 * alone) by its catalog sentence (`failure_detail.*`); any other detail (a code this screen does not know) as sent. */
export function failureDetail(t: Translate, te: HasKey, detail: string | null | undefined): string {
  const raw = detail?.trim() ?? ''
  if (!raw) return ''
  const stop = raw.startsWith('review_not_passed:') ? raw.slice('review_not_passed:'.length) : raw
  return /^[a-z_]+$/.test(stop) && te(k(`failure_detail.${stop}`)) ? t(k(`failure_detail.${stop}`)) : raw
}

/** The failure in one line: its card and why (the detail the server gave in brackets, in words when known). */
export function failureLine(t: Translate, te: HasKey, result: FlowCommandResult): string {
  const failure = lineFailure(result.failure)
  if (!failure) return ''
  const reason = te(k(`failure.${failure.code}`)) ? t(k(`failure.${failure.code}`)) : t(k('failure.other'))
  const where = failure.title ? `${failure.title}: ` : ''
  const detail = failureDetail(t, te, failure.detail)
  return `${where}${reason}${detail ? ` (${detail})` : ''}`
}

/**
 * F138 TC4: the refusal reasons the run result window words (`gui.runResult.refusal.*`); any other is shown by its code.
 * F138 v3 §2: the role assignment stage's causes told as the same codes (system_ai_disabled, ai_deleted, ai_not_allowed,
 * ai_check_unreadable).
 */
export const REFUSAL_REASONS = ['owner_no_project_access', 'owner_inactive', 'owner_missing', 'ai_disabled', 'personal_not_runnable', 'project_inactive', 'owner_check_unreadable', 'stored_provider_not_selectable',
  'system_ai_disabled', 'ai_deleted', 'ai_not_allowed', 'ai_check_unreadable'] as const

/** The failure's refused card AI in words: what was blocked, which AI (and whose), what to do, and the reason code. */
export interface RefusalCauseView {
  readonly title: string
  readonly ai: string | null
  readonly action: string | null
  readonly code: string
}

/**
 * F138 TC4: the run result window's cause box — the real reason a card's AI was refused at its start
 * (`failure.cause`, told by the server), instead of the bare "AI를 시작하지 못했습니다". Null when the server told none.
 */
export function refusalCause(t: Translate, te: HasKey, result: FlowCommandResult | null): RefusalCauseView | null {
  const cause = result?.failure?.cause
  return cause ? causeView(t, te, cause, result?.failure?.role ?? null) : null
}

function causeView(t: Translate, te: HasKey, cause: FlowCommandRefusalCause, role: string | null): RefusalCauseView {
  const known = (REFUSAL_REASONS as readonly string[]).includes(cause.reason)
  const roleAi = role && te(k(`ai.${role}`)) ? t(k(`ai.${role}`)) : t(k('ai.execution'))
  const name = cause.providerName ?? cause.providerId
  const ai = name
    ? (cause.ownerName ? t(k('refusal.ai_owner'), { role: roleAi, name, owner: cause.ownerName }) : t(k('refusal.ai_only'), { role: roleAi, name }))
    : null
  return {
    title: known ? t(k(`refusal.title.${cause.reason}`)) : t(k('refusal.title_other')),
    ai,
    action: known ? t(k(`refusal.action.${cause.reason}`)) : null,
    code: cause.reason,
  }
}

/**
 * F138 v3 (C6): a message's full error as [상세] shows (and copies) it — a refused start told its cause by the server
 * (`message.cause`; the server's text then carries `reason: <code>`) gains the cause box's words as its `detail:` line:
 * `detail: <what was blocked> (<which AI · whose>)`. Any other message: the server's text as it is.
 */
export function messageErrorText(t: Translate, te: HasKey, message: FlowCommandMessage): string | null {
  if (!message.errorText || !message.cause) return message.errorText
  const view = causeView(t, te, message.cause, ROLE_OF_INVOCATION[message.role ?? ''] ?? message.role)
  return `${message.errorText}\ndetail: ${view.title}${view.ai ? ` (${view.ai})` : ''}`
}

/** a record's role (`inv_role`) as the role whose AI it ran (`gui.runResult.ai.*`). */
const ROLE_OF_INVOCATION: Readonly<Record<string, string>> = {
  instruction: 'instruction', execution: 'execution', review: 'review', instruction_review: 'review', rework: 'execution',
}

/** The details window's head line: state · steps · scope. */
export function summaryLine(t: Translate, te: HasKey, result: FlowCommandResult): string {
  return [stateLabel(t, te, result), t(k('steps_summary'), { n: result.nodes.length }), scopeLabel(t, result)].join(' · ')
}

/** The AIs a role used in the command, in words (none: "없음"). */
export function roleUseLabel(t: Translate, te: HasKey, uses: readonly FlowCommandRoleUse[]): string {
  if (uses.length === 0) return t(k('use.none'))
  const names = uses.map((use) => (use.kind === 'ai' ? use.aiName ?? use.aiId ?? '—' : word(t, te, `use.${use.kind}`, use.kind)))
  return [...new Set(names)].join(', ')
}

export function roleLabel(t: Translate, te: HasKey, message: FlowCommandMessage): string {
  if (message.kind === 'event') return t(k(message.error ? 'role.failure' : 'role.event'))
  return message.role ? word(t, te, `role.${message.role}`, message.role) : '—'
}

/** The model a record requested and the one confirmed, told apart (§3.10). */
export function modelLabel(t: Translate, message: FlowCommandMessage): string {
  if (message.kind !== 'invocation') return ''
  const requested = message.requested?.models[0] ?? message.requested?.aiId ?? '—'
  const confirmedModels = message.confirmed?.models ?? []
  const confirmed = confirmedModels.length > 0 ? confirmedModels.join(', ') : t(k('model.unknown'))
  const ai = message.confirmed?.aiName ?? message.confirmed?.aiId ?? message.requested?.aiId
  return `${ai ? `${ai} · ` : ''}${t(k('model.requested'))} ${requested} → ${t(k('model.confirmed'))} ${confirmed}`
}

export function timeLabel(at: string | null, locale: string): string {
  if (!at) return ''
  const date = new Date(at)
  return Number.isNaN(date.getTime()) ? at : date.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

/** An event message's own line (a node moving, or a failure with its detail — [상세] keeps the code, F138 v3 C7). */
export function eventLine(t: Translate, te: HasKey, event: FlowCommandMessage): string {
  const message = eventFailure(event)
  if (message.error) {
    const reason = message.code && te(k(`failure.${message.code}`)) ? t(k(`failure.${message.code}`)) : (message.code ?? '')
    const detail = failureDetail(t, te, message.detail)
    return `${reason}${detail ? ` (${detail})` : ''}`
  }
  const from = message.from ? word(t, te, `status.${message.from}`, message.from) : '—'
  const to = message.to ? word(t, te, `status.${message.to}`, message.to) : '—'
  return `${from} → ${to}${message.code ? ` · ${message.code}` : ''}`
}

/** What a message's body is when it is not the launch's own output (empty: it is, or the message is an event). */
export function bodyNote(t: Translate, message: FlowCommandMessage): string {
  if (message.kind !== 'invocation') return ''
  if (message.bodySource === 'not_preserved') return t(k('body_source.not_preserved'))
  if (message.bodySource === 'run') return t(k('body_source.run'))
  return ''
}

/** Every message as plain text for [전체 복사]: a head line per message, its body and its full error. */
export function copyText(t: Translate, te: HasKey, result: FlowCommandResult, locale: string): string {
  const head = summaryLine(t, te, result)
  const blocks = result.messages.map((message) => {
    const parts = [roleLabel(t, te, message), message.title ?? message.nodeKey ?? '', modelLabel(t, message), timeLabel(message.at, locale)]
      .filter(Boolean)
    const body = message.kind === 'invocation' ? message.body : eventLine(t, te, message)
    const note = bodyNote(t, message)
    const error = messageErrorText(t, te, message)
    return [`[${parts.join(' · ')}]`, note ? `(${note})` : '', body, error ? `${t(k('error_head'))}:\n${error}` : '']
      .filter(Boolean)
      .join('\n')
  })
  return [head, ...blocks].join('\n\n-----\n\n')
}
