import { describe, expect, it } from 'vitest'
import qnaMessages from '@/features/qna/messages'
import { qnaAiFailureKey, qnaAskFailureKey, qnaErrorKey, qnaFailureKey, type QnaFailureKind } from '@/features/qna/qnaModel'

const kinds: QnaFailureKind[] = ['running', 'no_provider', 'disposed', 'forbidden', 'not_found', 'invalid', 'network', 'other']

const lookup = (messages: Record<string, unknown>, key: string) =>
  key.split('.').reduce<unknown>((node, part) => (node && typeof node === 'object' ? (node as Record<string, unknown>)[part] : undefined), messages)

describe('refusal and error keys', () => {
  it('names one failure key and one error key per kind', () => {
    expect(kinds.map(qnaFailureKey)).toEqual(kinds.map((kind) => `failure.${kind}`))
    expect(kinds.map(qnaErrorKey)).toEqual(['error.other', 'error.other', 'error.other', 'error.forbidden', 'error.not_found', 'error.other', 'error.network', 'error.other'])
  })

  it('names one key per kind for a refused question, with no provider kind of its own', () => {
    expect(kinds.map((kind) => qnaAskFailureKey(kind))).toEqual([
      'ask_failure.running',
      'ask_failure.other',
      'ask_failure.disposed',
      'ask_failure.forbidden',
      'ask_failure.not_found',
      'ask_failure.invalid',
      'ask_failure.network',
      'ask_failure.other',
    ])
  })

  it('names one key per kind for a refused AI request, and other for the kinds the request cannot meet', () => {
    expect(kinds.map((kind) => qnaAiFailureKey(kind))).toEqual([
      'ai_failure.running',
      'ai_failure.no_provider',
      'ai_failure.disposed',
      'ai_failure.forbidden',
      'ai_failure.not_found',
      'ai_failure.other',
      'ai_failure.network',
      'ai_failure.other',
    ])
  })
})

describe('wording of the keys', () => {
  it.each(['ko', 'en', 'ja'] as const)('has %s wording for every key the rules produce', (locale) => {
    const keys = [
      ...['read_only_conflict', 'read_only_archived', 'disposed', 'ai_running', 'busy'].map((reason) => `reason.${reason}`),
      ...kinds.map(qnaFailureKey),
      ...kinds.map(qnaErrorKey),
      // the tab shows two chips for the three model states (waiting and open read as unanswered).
      ...['unanswered', 'answered'].map((state) => `state.${state}`),
      ...['human', 'human_named', 'ai_named', 'ai_run_only', 'ai_no_evidence', 'unknown'].map((side) => `side.${side}`),
    ]
    for (const key of keys) expect(typeof lookup(qnaMessages[locale] as Record<string, unknown>, key), `${locale} ${key}`).toBe('string')
  })

  it.each(['ko', 'en', 'ja'] as const)('has %s wording for the window context and the body reasons', (locale) => {
    for (const key of ['reason.body_unreadable', 'reason.body_unconfirmed', 'reason.history', 'detail.doc', 'detail.asked_at', 'detail.answered_at', 'detail.run_id', 'options_list']) {
      expect(typeof lookup(qnaMessages[locale] as Record<string, unknown>, key), `${locale} ${key}`).toBe('string')
    }
  })

  it.each(['ko', 'en', 'ja'] as const)('has %s wording for the question line and the AI line, and no empty-list sentence', (locale) => {
    const messages = qnaMessages[locale] as Record<string, unknown>
    const keys = [
      'ask',
      'ask_placeholder',
      'ask_failed',
      'ai_request',
      'ai_provider',
      'ai_provider_loading',
      'ai_provider_none',
      'ai_waiting',
      'ai_failed',
      'failure.no_provider',
      ...['read_only_conflict', 'disposed', 'ai_running', 'asking', 'busy'].map((reason) => `ask_reason.${reason}`),
      ...['read_only_conflict', 'disposed', 'ai_running', 'requesting', 'asking', 'busy', 'no_provider'].map((reason) => `ai_reason.${reason}`),
      ...kinds.map((kind) => qnaAskFailureKey(kind)),
      ...kinds.map((kind) => qnaAiFailureKey(kind)),
    ]
    for (const key of keys) expect(typeof lookup(messages, key), `${locale} ${key}`).toBe('string')
    expect(lookup(messages, 'empty')).toBeUndefined()
    // The AI refusal does not say the question was registered: the request is its own step.
    for (const kind of kinds) expect(String(lookup(messages, qnaAiFailureKey(kind)))).not.toMatch(/질문은 등록|was registered|質問は登録/)
  })

  it('keeps the same keys in the three locales', () => {
    const shape = (node: unknown): unknown =>
      node && typeof node === 'object' ? Object.fromEntries(Object.entries(node as Record<string, unknown>).map(([key, value]) => [key, shape(value)])) : 'text'
    expect(shape(qnaMessages.en)).toEqual(shape(qnaMessages.ko))
    expect(shape(qnaMessages.ja)).toEqual(shape(qnaMessages.ko))
  })
})
