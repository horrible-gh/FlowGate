import { describe, expect, it } from 'vitest'
import { qnaAvailability, qnaBodyContext, qnaBodyLine, qnaDisabledReason, type QnaBodyContext, type QnaBodyFacts, type QnaInput } from '@/features/qna/qnaModel'

const DOC = 'doc-main'
const line = (fields: Record<string, unknown> = {}) => ({ docId: DOC, docType: 'B', hasBody: true, unreadable: false, ...fields })
const base: QnaInput = { readOnly: null, groupDisposed: false, aiRunning: false, busy: false }

describe('the body of the document before answering', () => {
  it.each([
    ['its card line has a body', { lines: [line()] }, 'readable'],
    ['an M line (always a body) whose body flag was not sent', { lines: [line({ docType: 'M', hasBody: undefined })] }, 'readable'],
    ['the body read failed', { lines: [line({ unreadable: true })] }, 'unreadable'],
    ['the body read failed on a line without a body', { lines: [line({ unreadable: true, hasBody: false })] }, 'unreadable'],
    ['a blank document whose body was read', { lines: [line({ hasBody: false, readable: true })] }, 'readable'],
    ['a blank document read as superseded', { lines: [line({ hasBody: false, readable: true })], superseded: true }, 'history'],
    ['a blank document not known to be current', { lines: [line({ hasBody: false, readable: true })], superseded: null }, 'unconfirmed'],
    ['no body and no word on its read', { lines: [line({ hasBody: false })] }, 'unconfirmed'],
    ['the body flag not sent', { lines: [line({ hasBody: undefined })] }, 'unconfirmed'],
    ['only another document’s line', { lines: [line({ docId: 'doc-other' })] }, 'unconfirmed'],
    ['no card line', { lines: [] }, 'unconfirmed'],
    ['no document', { docId: null, lines: [line({ docId: null })] }, 'unconfirmed'],
    ['history (an earlier document opened exactly)', { lines: [line()], history: true }, 'history'],
    ['a superseded document', { lines: [line()], superseded: true }, 'history'],
    ['history wins over an unreadable body', { lines: [line({ unreadable: true })], history: true }, 'history'],
    // The document read: back and not superseded (false), or not known (null: not back, or failed).
    ['a body of a document read as current', { lines: [line()], superseded: false }, 'readable'],
    ['a body of a document not known to be current', { lines: [line()], superseded: null }, 'unconfirmed'],
    ['an M line of a document not known to be current', { lines: [line({ docType: 'M', hasBody: undefined })], superseded: null }, 'unconfirmed'],
    ['an unreadable body while the document read is not back', { lines: [line({ unreadable: true })], superseded: null }, 'unreadable'],
    ['history while the document read is not back', { lines: [line()], history: true, superseded: null }, 'history'],
  ] as const)('%s gives %s', (_label, facts, context) => {
    expect(qnaBodyContext({ docId: DOC, ...(facts as Partial<QnaBodyFacts>) } as QnaBodyFacts)).toBe(context)
  })

  it.each([
    ['readable', null, null],
    ['unreadable', 'reason.body_unreadable', 'reason.body_unreadable'],
    ['unconfirmed', 'reason.body_unconfirmed', 'reason.body_unconfirmed'],
    ['history', 'reason.history', null],
  ] as const)('a %s body closes answering and asking an AI with %s and the window line %s, and leaves asking and reading', (body, reason, windowLine) => {
    const availability = qnaAvailability({ ...base, body: body as QnaBodyContext })
    const closed = reason === null ? { visible: true, enabled: true, reason: null } : { visible: false, enabled: false, reason }
    expect(availability.answer).toEqual(closed)
    expect(availability.ai_request).toEqual(closed)
    expect(availability.ask).toEqual({ visible: true, enabled: true, reason: null })
    expect(availability.read).toEqual({ visible: true, enabled: true, reason: null })
    expect(qnaBodyLine(availability)).toBe(windowLine)
  })

  it('adds no condition when no body is given, and lets a Flow whose answers stay closed keep its own reason and no line', () => {
    expect(qnaAvailability(base).answer).toEqual({ visible: true, enabled: true, reason: null })
    for (const fields of [{ readOnly: 'conflict' as const }, { groupDisposed: true }]) {
      const availability = qnaAvailability({ ...base, ...fields, body: 'unreadable' })
      expect(availability.answer.visible).toBe(false)
      expect(availability.answer.reason).toBe(qnaDisabledReason({ ...base, ...fields }))
      expect(qnaBodyLine(availability)).toBeNull()
    }
  })

  it('keeps the other reasons of a readable body (an AI run, an answer in flight)', () => {
    expect(qnaAvailability({ ...base, aiRunning: true, body: 'readable' }).answer).toEqual({ visible: true, enabled: false, reason: 'reason.ai_running' })
    expect(qnaAvailability({ ...base, busy: true, body: 'readable' }).ai_request).toEqual({ visible: true, enabled: false, reason: 'ai_reason.busy' })
  })
})
