import { describe, expect, it } from 'vitest'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import ko from '@/app/i18n/ko'
import {
  CARD_APPROVAL_CODES,
  CARD_CODE_RUN_REASONS,
  CARD_STATE_KEYS,
  aiUnavailableTipReason,
  cardApprovalFailureView,
  cardStateReasonText,
  cardStateView,
  codeRunReasonText,
  type CardRunFacts,
} from '@/features/designer/center/graph/cardStateView'

const run = (status: string | null, fields: Partial<CardRunFacts> = {}): CardRunFacts => ({ status, ...fields })
const idle = { runningExecutionCount: 0, requestedExecutionCount: 0 }

/** Compact row: key, phase, tone, approvable. */
const row = (facts: CardRunFacts | null) => {
  const view = cardStateView(facts)
  return view ? [view.key, view.phase, view.tone, view.approvable ? 'approve' : '-'] : null
}

/** Compact row: key, phase, tone. */
const shortRow = (facts: CardRunFacts) => {
  const view = cardStateView(facts)
  return view ? [view.key, view.phase, view.tone] : null
}

describe('cardStateView: the three card states', () => {
  it.each([
    // node run                                                   key                    phase       tone       approve
    ['open with an instruction stage', run('open', { stage: 'instruction' }), ['writing_instruction', 'working', 'info', '-']],
    ['open with a result stage', run('open', { stage: 'result' }), ['writing_result', 'working', 'info', '-']],
    ['open with no stage (a run of an older server, a person\'s card)', run('open', { stage: null }), ['working', 'working', 'info', '-']],
    ['review while an AI still works (its run, the review loop)', run('review', { awaitingApproval: false }), ['working', 'working', 'info', '-']],
    ['review with no awaiting approval sent', run('review'), ['working', 'working', 'info', '-']],
    ['review awaiting approval', run('review', { awaitingApproval: true, stage: 'result' }), ['needs_intervention', 'other', 'warning', '-']],
    ['done', run('done', { awaitingApproval: false }), ['approved', 'approved', 'success', '-']],
    ['a rejected root that is not awaiting approval', run('rejected', { awaitingApproval: false }), ['rejected', 'other', 'danger', '-']],
    ['pending', run('pending'), ['pending', 'other', 'neutral', '-']],
    ['closed', run('closed'), ['closed', 'other', 'neutral', '-']],
  ] as const)('reads %s as a card state from the node run alone', (_label, facts, expected) => {
    expect(row(facts)).toEqual(expected)
  })

  it('treats a done card as approved whatever else the run says, because a next-step stop is not a card state', () => {
    // Approved while the run was stopped: the node is done, only its successors wait (the run band's line).
    expect(row(run('done', { awaitingApproval: true }))).toEqual(['approved', 'approved', 'success', '-'])
    expect(row(run('done', { stage: 'result' }))).toEqual(['approved', 'approved', 'success', '-'])
  })

  it('never offers approval on a rejected root, even if the server said it waits', () => {
    expect(cardStateView(run('rejected', { awaitingApproval: true }))!.approvable).toBe(false)
  })

  it('gives no card state for no run or an unknown status, so the Canvas keeps its own state', () => {
    expect(cardStateView(null)).toBeNull()
    expect(cardStateView(undefined)).toBeNull()
    expect(cardStateView(run(null))).toBeNull()
    expect(cardStateView(run('waiting_review'))).toBeNull()
  })

  it('has a label for every state in the three languages', () => {
    for (const messages of [ko, en, ja]) {
      for (const key of CARD_STATE_KEYS) expect(typeof messages.designer.center.card_states[key]).toBe('string')
    }
    // A circle mark means actually running; the done label means done and the ready label means not opened yet.
    expect(ko.designer.center.card_states).toMatchObject({ writing_instruction: '◌ 지시서 작성 중', writing_result: '◌ 결과 작성 중', working: '◌ 실행 중', needs_intervention: '개입 필요', approved: '완료', pending: '준비' })
    expect(cardStateView(run('review', { awaitingApproval: true }))!.labelKey).toBe('gui.designer.center.card_states.needs_intervention')
  })
})

describe('cardStateView: working, waiting and failed are told apart', () => {
  it.each([
    // node run (as the Canvas and run read send it)                                       key               phase       tone
    ['an AI writing with a running execution', run('open', { stage: 'result', runningExecutionCount: 1, requestedExecutionCount: 0 }), ['writing_result', 'working', 'info']],
    ['an AI about to start with a requested execution', run('open', { stage: 'result', runningExecutionCount: 0, requestedExecutionCount: 1 }), ['writing_result', 'working', 'info']],
    ['an instruction AI writing', run('open', { stage: 'instruction', runningExecutionCount: 1 }), ['writing_instruction', 'working', 'info']],
    ['a person\'s card where nothing runs', run('open', { stage: null, ...idle }), ['waiting_writer', 'awaiting', 'neutral']],
    ['an AI card whose AI is not started yet or handed back', run('open', { stage: 'result', ...idle }), ['waiting_writer', 'awaiting', 'neutral']],
    ['a question on its document waiting for an answer', run('open', { stage: 'result', question: true, ...idle }), ['waiting_answer', 'awaiting', 'neutral']],
    ['an AI that ended without a result', run('open', { stage: 'result', dispatchErrorCode: 'no_result', ...idle }), ['no_result', 'other', 'warning']],
    ['an AI run that failed', run('open', { stage: 'result', dispatchErrorCode: 'ai_invoke_failed', ...idle }), ['incomplete', 'other', 'warning']],
    ['an AI start that was refused', run('open', { stage: 'result', dispatchErrorCode: 'provider_unavailable', ...idle }), ['incomplete', 'other', 'warning']],
    ['no counts sent by an older server', run('open', { stage: null }), ['working', 'working', 'info']],
    ['a review whose review loop works', run('review', { awaitingApproval: false, runningExecutionCount: 1 }), ['working', 'working', 'info']],
    ['a review awaiting approval', run('review', { awaitingApproval: true, ...idle }), ['needs_intervention', 'other', 'warning']],
    ['a done card', run('done', idle), ['approved', 'approved', 'success']],
  ] as const)('tells %s apart by its counts', (_label, facts, expected) => {
    expect(shortRow(facts)).toEqual(expected)
  })

  it('never makes a waiting card approvable and has both waits in three languages', () => {
    expect(cardStateView(run('open', idle))!.approvable).toBe(false)
    expect(ko.designer.center.card_states).toMatchObject({ waiting_writer: '작성 대기', waiting_answer: '응답 대기' })
    for (const messages of [en, ja]) {
      expect(typeof messages.designer.center.card_states.waiting_writer).toBe('string')
      expect(typeof messages.designer.center.card_states.waiting_answer).toBe('string')
    }
  })
})

describe('cardStateView: a test card with broken cases left', () => {
  const STOPPED = 'review_not_passed:cases_left_broken'
  const label = (messages: typeof ko, facts: CardRunFacts) => {
    const state = cardStateView(facts)!
    const text = state.labelKey.split('.').slice(1).reduce<unknown>((at, part) => (at as Record<string, unknown>)?.[part], messages) as string
    return text.replace('{n}', String(state.labelParams?.n))
  }
  const stopped = (leftBroken: number | null) => run('review', { awaitingApproval: true, leftBroken, intervention: { kind: 'needs_intervention', reason: STOPPED, stop_detail: 'review_verdict_hold' } })
  const wentOn = (left_broken: number | null) => run('done', { reviewExhaustionApproval: { review_count: 1, left_broken } })

  it('words a stopped card and a card that went on with their broken case counts', () => {
    expect(shortRow(stopped(2))).toEqual(['needs_intervention', 'other', 'danger'])
    expect(label(ko, stopped(2))).toBe('미승인 · 불량 2')
    expect(label(ko, run('review', { awaitingApproval: true, leftBroken: 1, approvalWaitReason: STOPPED }))).toBe('미승인 · 불량 1')
    expect(shortRow(wentOn(3))).toEqual(['approved', 'approved', 'warning'])
    expect(label(ko, wentOn(3))).toBe('미검수 승인 · 불량 3')
    expect(label(en, stopped(2))).toBe('Not approved · Broken 2')
    expect(label(ja, wentOn(3))).toBe('未検収承認 · 不良 3')
    // the label says it all: no code follows it in the hover title
    for (const facts of [stopped(2), wentOn(3), stopped(0)]) expect(cardStateReasonText(cardStateView(facts), (key) => key)).toBeNull()
  })

  it('keeps the plain labels without a broken case, a work card\'s spent review count included', () => {
    expect(cardStateView(stopped(0))!.labelKey).toBe('gui.designer.center.card_states.needs_intervention')
    expect(cardStateView(wentOn(null))).toMatchObject({ labelKey: 'gui.designer.center.card_states.approved', reason: 'approved_after_review_exhausted:1' })
  })
})

describe('cardApprovalFailureView: a refused approval by its code', () => {
  it.each([
    // code                          status  kind         reread  keep button
    ['result_changed', 409, 'changed', true, false],
    ['group_ai_running', 409, 'busy', false, true],
    ['card_approval_busy', 409, 'busy', false, true],
    ['ai_running', 409, 'busy', false, true],
    ['already_approved', 409, 'stale', true, false],
    ['node_not_in_review', 409, 'stale', true, false],
    ['no_result', 409, 'stale', true, false],
    ['node_not_started', 409, 'stale', true, false],
    ['document_approval_refused', 409, 'refused', true, false],
    ['approval_forbidden', 403, 'forbidden', false, false],
    ['flow_access_denied', 403, 'forbidden', false, false],
    ['run_not_active', 409, 'inactive', true, false],
    ['node_is_gate', 409, 'inactive', true, false],
    ['flow_disposed', 409, 'inactive', true, false],
    [null, 403, 'forbidden', false, false],
    [null, 500, 'other', false, true],
    ['something_new', 409, 'other', false, true],
  ] as const)('groups the refusal code %s with status %s as %s', (code, status, kind, reread, keepButton) => {
    expect(cardApprovalFailureView(code, status)).toMatchObject({ kind, reread, keepButton })
  })

  it('treats no answer as a network failure and keeps the button', () => {
    expect(cardApprovalFailureView(null, null, true)).toMatchObject({ kind: 'network', keepButton: true, labelKey: 'gui.designer.center.approval.failure.network' })
  })

  it('uses the sentence of a code that has its own and the sentence of its kind for the rest', () => {
    expect(cardApprovalFailureView('result_changed', 409).labelKey).toBe('gui.designer.center.approval.failure.result_changed')
    expect(cardApprovalFailureView('flow_access_denied', 403).labelKey).toBe('gui.designer.center.approval.failure.forbidden')
    expect(cardApprovalFailureView('run_not_active', 409).labelKey).toBe('gui.designer.center.approval.failure.inactive')
    expect(cardApprovalFailureView('weird', 409).labelKey).toBe('gui.designer.center.approval.failure.other')
  })

  it('has every refusal sentence and the approve wording in the three languages', () => {
    const keys = [...CARD_APPROVAL_CODES, 'forbidden', 'inactive', 'network', 'other']
    for (const messages of [ko, en, ja]) {
      const approval = messages.designer.center.approval as Record<string, unknown>
      for (const key of ['approve', 'hint', 'done', 'refused_document', 'refused_reason', 'approved_documents']) expect(typeof approval[key], key).toBe('string')
      expect(Object.keys(approval.failure as Record<string, string>).sort()).toEqual([...keys].sort())
    }
  })
})

describe('a TEST card whose server code run stopped its result stage names why', () => {
  const tr = (messages: typeof ko) => (key: string) =>
    key.split('.').slice(1).reduce<unknown>((at, part) => (at as Record<string, unknown>)?.[part], messages) as string
  // the result stage failed with the code run's cause: the run read's wait reason (ai_unavailable, the cause as detail)
  const stopped = (cause: string) => cardStateView(run('open', {
    stage: 'result', dispatchErrorCode: cause, waitReason: { code: 'ai_unavailable', detail: cause, role: 'execution' }, ...idle,
  }))

  it('words a refused code run with its code in the AI Unavailable bubble and the reason text', () => {
    const state = stopped('test_code_run_refused:attempt_worktree_prepare_failed:group_input_missing')
    expect(state!.key).toBe('ai_unavailable')
    const t = tr(ko)
    expect(aiUnavailableTipReason(state, t)).toBe('테스트 코드 실행을 시작하지 못함 (attempt_worktree_prepare_failed:group_input_missing)')
    expect(cardStateReasonText(state, t)).toBe('테스트 코드 실행을 시작하지 못함 (attempt_worktree_prepare_failed:group_input_missing)')
  })

  it('words a code run that ended without results', () => {
    expect(aiUnavailableTipReason(stopped('test_code_run_failed:basis_capture_failed'), tr(en)))
      .toBe('The test code run ended without results (basis_capture_failed)')
  })

  it('leaves any other ai_unavailable reason as before', () => {
    expect(aiUnavailableTipReason(stopped('test_case_results_missing'), tr(ko))).toBeNull()
    expect(codeRunReasonText('test_code_run_refusedX:1', tr(ko))).toBeNull()
  })

  it('has both sentences in the three languages', () => {
    for (const messages of [ko, en, ja]) {
      for (const key of CARD_CODE_RUN_REASONS) expect(typeof (messages.designer.center.card_refusal_reasons as Record<string, string>)[key]).toBe('string')
    }
  })
})
