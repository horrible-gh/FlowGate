import { describe, expect, it } from 'vitest'
import { QNA_OPERATION_CLASS, qnaAiDisabledReason, qnaAskDisabledReason, qnaAvailability, qnaDisabledReason, type QnaInput } from '@/features/qna/qnaModel'
import type { QnaReadOnly } from '@/features/qna/qnaTarget'

const base: QnaInput = { readOnly: null, groupDisposed: false, aiRunning: false, busy: false, asking: false, requesting: false }

describe('answering availability', () => {
  it('classes reading as a query and answering, asking and asking an AI as changes', () => {
    expect(QNA_OPERATION_CLASS).toEqual({ read: 'query', answer: 'change', ask: 'change', ai_request: 'change' })
  })

  it.each([
    // read-only rows: a revision view answers as the draft view does; a Flow whose answers stay closed (conflict, disposed) shows no answer, question or AI line.
    ['draft view (none)', { readOnly: null }, true, null, true],
    ['ownership conflict', { readOnly: 'conflict' }, false, 'reason.read_only_conflict', false],
    ['archived Flow', { readOnly: 'archived' }, false, 'reason.read_only_archived', true],
    ['graph revision view', { readOnly: 'revision' }, true, null, true],
    ['conflict with every other fact set', { readOnly: 'conflict', groupDisposed: true, aiRunning: true, busy: true }, false, 'reason.read_only_conflict', false],
    ['revision, disposed and AI running', { readOnly: 'revision', groupDisposed: true, aiRunning: true }, false, 'reason.disposed', false],
    ['revision and AI running', { readOnly: 'revision', aiRunning: true }, false, 'reason.ai_running', true],
    ['disposed', { groupDisposed: true }, false, 'reason.disposed', false],
    ['disposed, AI running and busy', { groupDisposed: true, aiRunning: true, busy: true }, false, 'reason.disposed', false],
    ['AI running', { aiRunning: true }, false, 'reason.ai_running', true],
    ['AI running and busy', { aiRunning: true, busy: true }, false, 'reason.ai_running', true],
    ['answer in flight', { busy: true }, false, 'reason.busy', true],
  ] as const)('%s gives enabled %s, reason %s, shown %s', (_label, fields, enabled, reason, shown) => {
    const input = { ...base, ...(fields as Partial<QnaInput>) }
    expect(qnaDisabledReason(input)).toBe(reason)
    expect(qnaAvailability(input)).toEqual({
      read: { visible: true, enabled: true, reason: null },
      answer: { visible: shown, enabled, reason },
      // asking and asking an AI close on the same reasons, worded for themselves (nothing of their own is on its way here).
      ask: { visible: shown, enabled, reason: reason === null ? null : reason.replace('reason.', 'ask_reason.') },
      ai_request: { visible: shown, enabled, reason: reason === null ? null : reason.replace('reason.', 'ai_reason.') },
    })
  })

  it.each(['conflict', 'revision', 'archived', null] as QnaReadOnly[])('keeps reading enabled when read only is %s', (readOnly) => {
    expect(qnaAvailability({ ...base, readOnly, groupDisposed: true, aiRunning: true, busy: true }).read.enabled).toBe(true)
  })
})

describe('asking availability', () => {
  it.each([
    ['open', {}, null, true],
    ['ownership conflict', { readOnly: 'conflict' }, 'ask_reason.read_only_conflict', false],
    ['revision view', { readOnly: 'revision' }, null, true],
    ['disposed', { groupDisposed: true, aiRunning: true, asking: true }, 'ask_reason.disposed', false],
    ['AI running', { aiRunning: true, asking: true, busy: true }, 'ask_reason.ai_running', true],
    ['a question on its way', { asking: true, busy: true }, 'ask_reason.asking', true],
    ['an answer on its way', { busy: true }, 'ask_reason.busy', true],
  ] as const)('%s gives reason %s, shown %s', (_label, fields, reason, shown) => {
    const input = { ...base, ...(fields as Partial<QnaInput>) }
    expect(qnaAskDisabledReason(input)).toBe(reason)
    expect(qnaAvailability(input).ask).toEqual({ visible: shown, enabled: reason === null, reason })
  })

  it('keeps answering open while a question is on its way', () => {
    expect(qnaAvailability({ ...base, asking: true }).answer).toEqual({ visible: true, enabled: true, reason: null })
  })

  it('lets asking follow answering when the caller gives no asking fact', () => {
    const { asking: _asking, ...withoutAsking } = base
    expect(qnaAvailability(withoutAsking).ask).toEqual({ visible: true, enabled: true, reason: null })
  })
})

describe('AI answer request availability', () => {
  it.each([
    ['open', {}, null, true],
    ['ownership conflict', { readOnly: 'conflict' }, 'ai_reason.read_only_conflict', false],
    ['revision view', { readOnly: 'revision' }, null, true],
    ['disposed', { groupDisposed: true, aiRunning: true, requesting: true }, 'ai_reason.disposed', false],
    ['AI running', { aiRunning: true, requesting: true, asking: true }, 'ai_reason.ai_running', true],
    ['a request on its way', { requesting: true, asking: true, busy: true }, 'ai_reason.requesting', true],
    ['a question on its way', { asking: true, busy: true }, 'ai_reason.asking', true],
    ['an answer on its way', { busy: true }, 'ai_reason.busy', true],
  ] as const)('%s yields availability reason %s, shown %s', (_label, fields, reason, shown) => {
    const input = { ...base, ...(fields as Partial<QnaInput>) }
    expect(qnaAiDisabledReason(input)).toBe(reason)
    expect(qnaAvailability(input).ai_request).toEqual({ visible: shown, enabled: reason === null, reason })
  })

  it('keeps answering and asking open while a request is on its way', () => {
    const availability = qnaAvailability({ ...base, requesting: true })
    expect(availability.answer.enabled).toBe(true)
    expect(availability.ask.enabled).toBe(true)
  })
})
