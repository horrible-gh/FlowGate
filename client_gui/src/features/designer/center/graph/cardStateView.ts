// v0.2 card presentation: automatic completion, intervention and system errors.
/** The node run facts the state is read from (FlowGraphNodeRun, the Canvas `node_run`). */
export interface CardRunFacts {
  /** `stop_detail` is the closed review loop's failure cause (`model_not_found`, ...), sent only when it told one. */
  readonly intervention?: { readonly kind: string; readonly reason: string | null; readonly stop_detail?: string | null } | null
  readonly waitReason?: { code: string; detail?: string | null; role?: string | null } | null
  readonly dispatchErrorCode?: string | null
  /** the failed AI call's short cause (`provider_capacity`, ...); absent: none told. */
  readonly dispatchErrorDetail?: string | null
  /** why the card's AI was refused at its start (`owner_no_project_access`, ...); absent: none told. */
  readonly startRefusalReason?: string | null
  readonly resultDocId?: string | null
  readonly status: string | null
  readonly awaitingApproval?: boolean
  readonly stage?: string | null
  /** the node attempt's running / requested AI executions (absent: not known). */
  readonly runningExecutionCount?: number
  readonly requestedExecutionCount?: number
  /** the card's document holds a question still unanswered. */
  readonly question?: boolean
  /** whose turn the card's question is (`ai_answering` "AI 답변 중" / `awaiting_human` "사람 답 대기"); absent: not told. */
  readonly questionState?: string | null
  /** (B-2): why the result was not approved automatically, or null / absent. */
  readonly reviewExhaustionApproval?: { review_count?: number | null; stage?: string | null; doc_id?: string | null; revision_no?: number | null; left_broken?: number | null } | null
  /** the server approved the test card itself: every case was judged, only the review verdict was missing. */
  readonly judgedApproval?: { doc_id?: string | null; revision_no?: number | null } | null
  /** the broken cases (불량) a stopped test card holds now, or null; absent when not sent. */
  readonly leftBroken?: number | null
  readonly approvalWaitReason?: string | null
  /** the report section's policy record; `unmet` = passed with the "방침 미충족" mark after the rejection cap. */
  readonly reportPolicy?: { readonly rejections?: number; readonly unmet?: boolean } | null
  /** the card is actually running (the server's `node_running`); absent: not known. */
  readonly nodeRunning?: boolean
}

export const CARD_STATE_KEYS = ['instruction_write_wait', 'result_write_wait', 'waiting', 'manual_write_wait', 'ai_setup_required', 'ai_unavailable', 'no_result', 'incomplete', 'waiting_answer', 'answering_ai', 'waiting_human_answer', 'waiting_writer', 'writing_instruction', 'writing_result', 'working', 'needs_intervention', 'system_error', 'approved', 'rejected', 'revised', 'pending', 'closed'] as const

export type CardStateKey = (typeof CARD_STATE_KEYS)[number]

export type CardStateTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger'

/** The three displayed states (Working · Awaiting approval · Approved), and the rest (Response · Awaiting authoring maps to awaiting). */
export type CardStatePhase = 'working' | 'awaiting' | 'approved' | 'other'

export interface CardStateView {
  readonly key: CardStateKey
  readonly phase: CardStatePhase
  readonly tone: CardStateTone
  /** Message key of the label. */
  readonly labelKey: string
  /** the label's values (the broken case count `n`); absent: the label takes none. */
  readonly labelParams?: { readonly n: number }
  /** The card may be approved now ([승인] is shown when the server allows the user): awaiting approval only. */
  readonly approvable: boolean
  /** (B-5): why an awaiting card was not approved automatically (tooltip only), else null. */
  readonly reason: string | null
  /** an intervention's failure cause (the closed review loop's `stop_detail`); absent when the server sent none. */
  readonly cause?: string | null
}

const view = (key: CardStateKey, phase: CardStatePhase, tone: CardStateTone, reason: string | null = null): CardStateView => ({
  key,
  phase,
  tone,
  labelKey: `gui.designer.center.card_states.${key}`,
  approvable: false,
  reason,
})

/** the wait reason of a test card the server left unapproved: broken cases remained and no next card takes them over. */
const CASES_LEFT_BROKEN = 'review_not_passed:cases_left_broken'

const countOf = (value: unknown): number => (typeof value === 'number' && value > 0 ? value : 0)

/** a stopped test card: "미승인 · 불량 N"; once no case is broken any more, the plain intervention state. */
function leftBrokenView(run: CardRunFacts): CardStateView {
  const n = countOf(run.leftBroken)
  return n > 0
    ? { ...view('needs_intervention', 'other', 'danger'), labelKey: 'gui.designer.center.card_states.not_approved_broken', labelParams: { n } }
    : view('needs_intervention', 'other', 'warning')
}

/**
 * an AI execution of the node runs or is requested; null when the server sent no counts.
 * the server's `node_running` (actual running, its AI review included) decides when it is sent.
 */
function executing(run: CardRunFacts): boolean | null {
  if (typeof run.nodeRunning === 'boolean') return run.nodeRunning
  if (run.runningExecutionCount === undefined && run.requestedExecutionCount === undefined) return null
  return (run.runningExecutionCount ?? 0) + (run.requestedExecutionCount ?? 0) > 0
}

/** a person's writing wait is named by the role that writes (instruction / Awaiting result authoring). */
const WRITE_WAIT_LABELS: Readonly<Record<string, CardStateKey>> = { instruction: 'instruction_write_wait', execution: 'result_write_wait' }

/** the short causes of a failed AI call (an `incomplete` card's reason, the node wire's
 * `dispatch.error_detail`) that are worded as a sentence of their own (`gui.designer.center.card_failure_reasons.*`). */
export const CARD_FAILURE_REASONS = ['provider_capacity', 'provider_failed', 'timeout', 'providers_exhausted'] as const

/** a `needs_intervention` card's reason worded as a sentence of its own, by message key
 * (`gui.designer.center.card_intervention_reasons.*`). Q #544: an exhausted review is re-reviewed by `Next Step` / `Run All`. */
export const CARD_INTERVENTION_REASONS: Readonly<Record<string, string>> = {
  'review_not_passed:review_count_exhausted': 'review_count_exhausted',
  // a review that ended without passing after its retries — the card stopped; the command moves it again.
  'review_not_passed:retry_exhausted': 'review_retry_exhausted',
  // the server chained as many reviews by itself as its limit allows — the card stopped; the command moves it again.
  review_chain_limit: 'review_chain_limit',
  // the answers require a new attempt nobody opened — the card is not called again until then.
  'action_required:new_attempt': 'action_required_new_attempt',
}

/**
 * why a card's AI was refused at its start (the node wire's `dispatch.start_failure.reason`) worded as one
 * line by message key (`gui.designer.center.card_refusal_reasons.*`) — the hover of the card's AI Unavailable badge
 * (and the Inspector state pill). An `ai_unavailable` card's reason is then `start_refusal:<reason>`; a reason this
 * screen does not know is shown as its code.
 */
export const CARD_REFUSAL_REASONS = ['owner_no_project_access', 'owner_inactive', 'owner_missing', 'ai_disabled', 'personal_not_runnable', 'project_inactive', 'owner_check_unreadable', 'stored_provider_not_selectable',
  // the role assignment stage's causes, told by the server as these codes in the wait's detail
  'system_ai_disabled', 'ai_deleted', 'ai_not_allowed', 'ai_check_unreadable'] as const
const REFUSAL_PREFIX = 'start_refusal:'

/**
 * the cause the AI Unavailable badge's bubble names after "AI Unavailable · " — a refused card AI's
 * reason worded (`cardStateReasonText`); null for another state, or a card whose cause is not told (an older record:
 * the bubble then says "AI 사용 불가" alone).
 */
export function aiUnavailableTipReason(
  state: { readonly key: string; readonly reason?: string | null } | null | undefined,
  t: (key: string) => string,
): string | null {
  if (state?.key !== 'ai_unavailable' || !state.reason) return null
  if (state.reason.startsWith(REFUSAL_PREFIX)) return reasonText(state, t)
  return codeRunReasonText(state.reason, t)
}

/**
 * why a TEST card's server code run stopped its result stage (server `ts_code_first`), the stage's fail cause an
 * `ai_unavailable` card carries as its wait detail: `test_code_run_refused:<code>[:<reason>]` — the run was not
 * admitted (`attempt_worktree_prepare_failed:group_input_missing`, `git_integration_disabled`, ...) — and
 * `test_code_run_failed:<error>` — it ended without the code Cases' results. Worded by message key
 * (`gui.designer.center.card_refusal_reasons.*`, beside the start refusals) as `<sentence> (<code>)`: the bubble and the Inspector name the cause
 * the run read keeps (`dispatch.error_code`), not the bare AI Unavailable label.
 */
export const CARD_CODE_RUN_REASONS = ['test_code_run_refused', 'test_code_run_failed'] as const

/** the shown text of a code run's stop (`CARD_CODE_RUN_REASONS`), null for any other reason. */
export function codeRunReasonText(reason: string | null | undefined, t: (key: string) => string): string | null {
  const raw = reason?.trim() ?? ''
  const at = raw.indexOf(':')
  const head = at < 0 ? raw : raw.slice(0, at)
  if (!(CARD_CODE_RUN_REASONS as readonly string[]).includes(head)) return null
  const code = at < 0 ? '' : raw.slice(at + 1).trim()
  const sentence = t(`gui.designer.center.card_refusal_reasons.${head}`)
  return code ? `${sentence} (${code})` : sentence
}

/** the failure causes of a closed review loop (an intervention's `stop_detail`) worded by message key
 * (`gui.designer.center.card_intervention_causes.*`), shown as `<sentence>(<code>)`; any other cause as sent. */
export const CARD_INTERVENTION_CAUSES = ['model_not_found', 'provider_capacity', 'provider_failed', 'timeout', 'providers_exhausted'] as const

/** the review loop's own stops (server review.py `AUTO_REJECT_FAILED_STOP_DETAIL`, `AUTHOR_REVISION_STOP_DETAIL`),
 * by their code (alone, or before `:`) → message key (`gui.designer.center.card_intervention_causes.*`). They are not a
 * failed AI call, so the sentence is shown alone; the server's wording stays in the run's records. */
export const CARD_INTERVENTION_STOP_CAUSES: Readonly<Record<string, string>> = {
  'automatic rejection failed': 'auto_reject_failed',
  awaiting_author_revision: 'awaiting_author_revision',
}

/** the shown text of an intervention's cause — a known code (alone, or before `:`) as `<sentence>(<cause>)`,
 * a review loop stop as its sentence alone, anything else as sent; null when there is none. */
export function cardInterventionCauseText(cause: string | null | undefined, t: (key: string) => string): string | null {
  const raw = cause?.trim()
  if (!raw) return null
  // The review checkpoint prefixes terminal remote failures; retain the full raw detail for display.
  const detail = raw.startsWith('remote final failure:') ? raw.slice('remote final failure:'.length).trim() : raw
  const code = detail.split(':')[0].trim()
  if (Object.prototype.hasOwnProperty.call(CARD_INTERVENTION_STOP_CAUSES, code)) {
    return t(`gui.designer.center.card_intervention_causes.${CARD_INTERVENTION_STOP_CAUSES[code]}`)
  }
  return (CARD_INTERVENTION_CAUSES as readonly string[]).includes(code)
    ? `${t(`gui.designer.center.card_intervention_causes.${code}`)}(${raw})`
    : raw
}

/**
 * The shown text of a card state's reason, one rule for every screen that
 * shows a `CardStateView` (the Canvas card title, the Inspector state pill): an `incomplete` card's known cause as its
 * ko / en / ja sentence; any other reason (an intervention's, an approval wait's, a cause this screen does not know) as
 * sent; null when the state has no reason. An intervention's failure cause (`cause`) follows it after ` · `
 * (`cardInterventionCauseText`); no cause, the same text as before.
 */
export function cardStateReasonText(
  state: { readonly key: string; readonly reason?: string | null; readonly cause?: string | null } | null | undefined,
  t: (key: string) => string,
): string | null {
  const reason = reasonText(state, t)
  const cause = cardInterventionCauseText(state?.cause, t)
  if (!cause) return reason
  return reason ? `${reason} · ${cause}` : cause
}

/** the reason of a test card the server approved itself (`judgedApproval`): an ordinary approval, told in the title. */
const JUDGED_BY_SERVER = 'judged_by_server'

/** The hover title of a card state: its label, and its reason in brackets. The server's own approval is one line. */
export function cardStateTitle(
  label: string,
  state: { readonly key: string; readonly reason?: string | null; readonly cause?: string | null } | null | undefined,
  t: (key: string) => string,
): string {
  const reason = cardStateReasonText(state, t)
  if (!reason) return label
  return state?.reason === JUDGED_BY_SERVER ? `${label} · ${reason}` : `${label} (${reason})`
}

function reasonText(
  state: { readonly key: string; readonly reason?: string | null } | null | undefined,
  t: (key: string) => string,
): string | null {
  if (!state || !state.reason) return null
  if (state.reason.startsWith('approved_after_review_exhausted:')) {
    const count = state.reason.split(':')[1]
    return t('gui.inspector.settings.after_review_exhausted.approved') + (count ? ` · ${count}` : '')
  }
  if (state.reason === JUDGED_BY_SERVER) return t('gui.designer.center.card_approval_reasons.judged_by_server')
  if (state.reason.startsWith('report_policy_unmet:')) {
    const count = state.reason.split(':')[1]
    return t('gui.inspector.documents.policy.unmet') + (count ? ` · ${t('gui.inspector.documents.policy.title')} ${count}` : '')
  }
  if (state.reason.startsWith(REFUSAL_PREFIX)) {
    const code = state.reason.slice(REFUSAL_PREFIX.length)
    return (CARD_REFUSAL_REASONS as readonly string[]).includes(code) ? t(`gui.designer.center.card_refusal_reasons.${code}`) : code
  }
  const codeRun = codeRunReasonText(state.reason, t)
  if (codeRun) return codeRun
  if (state.key === 'incomplete' && (CARD_FAILURE_REASONS as readonly string[]).includes(state.reason)) {
    return t(`gui.designer.center.card_failure_reasons.${state.reason}`)
  }
  if (state.key === 'needs_intervention' && Object.prototype.hasOwnProperty.call(CARD_INTERVENTION_REASONS, state.reason)) {
    return t(`gui.designer.center.card_intervention_reasons.${CARD_INTERVENTION_REASONS[state.reason]}`)
  }
  return state.reason
}

/**
 * a card waiting on its unanswered question, by whose turn the server says it is
 * (`questionState`) — "AI 답변 중" while an AI holds it (the run works on: working, info) and "사람 답 대기" once it is a
 * person's (awaiting, warning: someone must answer). Null when the server did not tell whose turn (an older server):
 * the caller keeps the single "응답 대기" as before.
 */
function questionTurnView(run: CardRunFacts): CardStateView | null {
  if (run.question !== true) return null
  if (run.questionState === 'ai_answering') return view('answering_ai', 'working', 'info')
  if (run.questionState === 'awaiting_human') return view('waiting_human_answer', 'awaiting', 'warning')
  return null
}

/** The card state of a node run, or null (no run, or a status this screen does not know). */
function runCardStateView(run: CardRunFacts | null | undefined): CardStateView | null {
  const status = run?.status?.trim() ?? ''
  const wait = run?.waitReason
  if ((status === 'open' || status === 'review') && run?.intervention) {
    const error = run.intervention.kind === 'system_error'
    if (!error && run.intervention.reason === CASES_LEFT_BROKEN) return leftBrokenView(run)
    const shown = view(error ? 'system_error' : 'needs_intervention', 'other', error ? 'danger' : 'warning', run.intervention.reason)
    const cause = typeof run.intervention.stop_detail === 'string' ? run.intervention.stop_detail.trim() : ''
    return cause ? { ...shown, cause } : shown          // no cause, the same view as before
  }
  // 0113 labels override presentation only. A 0105 approval remains available with its raw reason.
  // An absent/null/unknown new wait reason takes the unchanged 0083/0105 branches below.
  if ((status === 'open' || status === 'review') && wait &&
      ['manual_write_wait', 'ai_setup_required', 'ai_unavailable'].includes(wait.code)) {
    const turn = run ? questionTurnView(run) : null
    if (turn) return turn
    const key = run?.question === true ? 'waiting_answer' : wait.code as CardStateKey
    const tone = key === 'ai_unavailable' ? 'danger' : key === 'ai_setup_required' ? 'warning' : 'neutral'
    // a refused card AI tells its real cause (the badge's hover), not the bare start_refused code
    // the role assignment stage's cause comes as the wait's detail (`ai_disabled` ...) — the same words
    const told = wait.detail && (CARD_REFUSAL_REASONS as readonly string[]).includes(wait.detail) ? wait.detail : ''
    const refusal = key === 'ai_unavailable' ? run?.startRefusalReason?.trim() || told : ''
    const reason = refusal ? `${REFUSAL_PREFIX}${refusal}` : wait.detail || wait.role || null
    const named = key === 'manual_write_wait' ? WRITE_WAIT_LABELS[wait.role ?? ''] : undefined
    const shown = view(key, 'awaiting', tone, reason)
    return { ...shown, ...(named ? { labelKey: `gui.designer.center.card_states.${named}` } : {}), approvable: false }
  }
  switch (status) {
    case 'done':
      // approved after the review count ran out (no review passed it) - still Approved, drawn in the warning tone
      // (flowNodeHeaderIcon: the check with an exclamation mark) so it is told apart from a reviewed approval at a glance.
      if (run?.reviewExhaustionApproval) {
        // a test card that went on with broken cases: "미검수 승인 · 불량 N"
        const n = countOf(run.reviewExhaustionApproval.left_broken)
        if (n > 0) return { ...view('approved', 'approved', 'warning'), labelKey: 'gui.designer.center.card_states.unreviewed_approved_broken', labelParams: { n } }
        return view('approved', 'approved', 'warning', `approved_after_review_exhausted:${run.reviewExhaustionApproval.review_count ?? ''}`)
      }
      // its report passed the policy check only as "Policy unmet" (the rejection cap) — Approved in the
      // warning tone, the reason naming how many policy rejections came first.
      return run?.reportPolicy?.unmet
        ? view('approved', 'approved', 'warning', `report_policy_unmet:${run.reportPolicy.rejections ?? ''}`)
        : view('approved', 'approved', 'success', run?.judgedApproval ? JUDGED_BY_SERVER : null)
    case 'review': {
      // a review card whose rework AI asked a question tells whose turn it is, once the server says so.
      const turn = run && run.awaitingApproval !== true && run.nodeRunning === false ? questionTurnView(run) : null
      if (turn) return turn
      if (run?.awaitingApproval !== true) return run?.nodeRunning === false ? view('waiting', 'awaiting', 'neutral') : view('working', 'working', 'info')
      const reason = run.approvalWaitReason?.trim() || null
      if (reason === CASES_LEFT_BROKEN) return leftBrokenView(run)
      return view('needs_intervention', 'other', 'warning', reason || 'completion_missing')
    }
    case 'open':
      if (!run?.resultDocId && run?.dispatchErrorCode === 'no_result') return view('no_result', 'other', 'warning')
      // its short cause as the reason (`card_failure_reasons`); the details stay in the logs.
      if (!run?.resultDocId && run?.dispatchErrorCode) return view('incomplete', 'other', 'warning', run.dispatchErrorDetail?.trim() || null)
      if (run && executing(run) === false) return questionTurnView(run) ?? view(run.question === true ? 'waiting_answer' : 'waiting_writer', 'awaiting', 'neutral')
      if (run?.stage === 'instruction') return view('writing_instruction', 'working', 'info')
      if (run?.stage === 'result') return view('writing_result', 'working', 'info')
      return view('working', 'working', 'info')
    case 'rejected':
      return view('rejected', 'other', 'danger')
    case 'pending':
      return view('pending', 'other', 'neutral')
    case 'closed':
      return view('closed', 'other', 'neutral')
    default:
      return null
  }
}

/**
 * What a refused [승인] (POST /runs/{run_id}/nodes/{node_key}/approval) asks of the screen:
 *   changed   409 result_changed — the result shown is not the node's any more: read the card again, tell it
 *   busy      409 group_ai_running · card_approval_busy · ai_running — keep the button, tell it (try later)
 *   stale     409 already_approved · node_not_in_review · no_result · node_not_started — read the card again
 *   refused   409 document_approval_refused — a document was refused (its id and reason are shown)
 *   forbidden 403 approval_forbidden (or no Flow access) — the approver lacks the permission
 *   inactive  409 run_not_active · flow_disposed · node_is_gate · Graph ownership — nothing to approve here
 *   other     anything else (no answer, an unknown code)
 */
export type CardApprovalFailureKind = 'changed' | 'busy' | 'stale' | 'refused' | 'forbidden' | 'inactive' | 'network' | 'other'

const FAILURE_KINDS: Readonly<Record<string, CardApprovalFailureKind>> = {
  result_changed: 'changed',
  group_ai_running: 'busy',
  card_approval_busy: 'busy',
  ai_running: 'busy',
  already_approved: 'stale',
  node_not_in_review: 'stale',
  no_result: 'stale',
  node_not_started: 'stale',
  node_not_found: 'stale',
  document_approval_refused: 'refused',
  approval_forbidden: 'forbidden',
  flow_access_denied: 'forbidden',
  token_kind_not_allowed: 'forbidden',
  run_not_active: 'inactive',
  run_not_found: 'inactive',
  flow_not_found: 'inactive',
  flow_disposed: 'inactive',
  node_is_gate: 'inactive',
  flow_owned_by_v01: 'inactive',
  flow_ownership_conflict: 'inactive',
}

export interface CardApprovalFailureView {
  readonly kind: CardApprovalFailureKind
  /** Message key of the code's own sentence (`gui.designer.center.approval.failure.<code>`), else the kind's. */
  readonly labelKey: string
  /** The Canvas and the run are read again after it (the card moved on the server). */
  readonly reread: boolean
  /** The [승인] button stays usable (busy: the same press may work a moment later). */
  readonly keepButton: boolean
}

/** Codes with a sentence of their own (the rest use their kind's). */
export const CARD_APPROVAL_CODES: readonly string[] = [
  'result_changed',
  'group_ai_running',
  'card_approval_busy',
  'ai_running',
  'already_approved',
  'node_not_in_review',
  'no_result',
  'node_not_started',
  'document_approval_refused',
  'approval_forbidden',
]

/** How a refused [승인] is handled and worded, by the server's code (403 without a known code: forbidden). */
export function cardApprovalFailureView(code: string | null, status: number | null = null, network = false): CardApprovalFailureView {
  let kind: CardApprovalFailureKind = network ? 'network' : code ? (FAILURE_KINDS[code] ?? 'other') : 'other'
  if (kind === 'other' && (status === 401 || status === 403)) kind = 'forbidden'
  const own = code !== null && CARD_APPROVAL_CODES.includes(code)
  return {
    kind,
    labelKey: `gui.designer.center.approval.failure.${own ? code : kind}`,
    reread: kind === 'changed' || kind === 'stale' || kind === 'refused' || kind === 'inactive',
    keepButton: kind === 'busy' || kind === 'network' || kind === 'other',
  }
}

/**
 * What a refusal names in its params (O1 4-1): for `document_approval_refused` the refused document, why
 * (`transition_refused`, a TR2 code …) and the documents approved before it; for `result_changed` the node's
 * current result. Kept with the refusal so every place that shows it (the Canvas toast, the Inspector bar) can.
 */
export interface CardApprovalRefusal {
  readonly docId: string | null
  readonly reason: string | null
  readonly detail: string | null
  readonly approvedDocIds: readonly string[]
  readonly resultDocId: string | null
}

const paramText = (value: unknown): string | null => (typeof value === 'string' && value.trim() ? value.trim() : null)

/** The refusal facts of a refused [승인]'s params (anything else: nothing named). */
export function cardApprovalRefusalOf(params: unknown): CardApprovalRefusal {
  const raw = (params && typeof params === 'object' ? params : {}) as Readonly<Record<string, unknown>>
  return {
    docId: paramText(raw.doc_id),
    reason: paramText(raw.reason),
    detail: paramText(raw.detail),
    approvedDocIds: Array.isArray(raw.approved_doc_ids) ? raw.approved_doc_ids.filter((id): id is string => typeof id === 'string' && !!id) : [],
    resultDocId: paramText(raw.result_doc_id),
  }
}

/** Both card surfaces use the latest run read, falling back to the Canvas for omitted facts. */
export function cardNodeRun(canvas: import('./flowGraph').FlowGraphNodeRun | null | undefined, run: import('./flowGraphSource').FlowRunNodeInfo | undefined): import('./flowGraph').FlowGraphNodeRun | null {
  if (!run) return canvas ?? null
  return { openedAt: null, finishedAt: null, resultDocId: null, ...canvas, ...run }
}

/** Document review is a display fact, without altering the run's status or wait-reason priority. */
export function cardStateView(run: CardRunFacts | null | undefined, reviewStatus?: string | null): CardStateView | null {
  const state = runCardStateView(run)
  if (state && (state.phase === 'working' || state.phase === 'approved' || ['needs_intervention', 'system_error', 'ai_setup_required', 'ai_unavailable', 'no_result', 'incomplete', 'rejected'].includes(state.key))) return state
  if (reviewStatus === 'rejected' || reviewStatus === 'revised') return view(reviewStatus, 'other', reviewStatus === 'rejected' ? 'warning' : 'info')
  return state
}
