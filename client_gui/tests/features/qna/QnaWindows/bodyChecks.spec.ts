import { beforeEach, describe, expect, it } from 'vitest'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { serverError } from '@testkit/network/httpErrors'
import { qnaDoc, qnaFlow, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaCardLine, qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaMountWindows, qnaModeBadge, qnaReceive, qnaSend, qnaWindowHas, qnaWindowOf, qnaWindowText, qnaWrite } from '@testkit/seed/features/qna/qnaWindowScreen'

const UNREADABLE = '본문을 읽을 수 없어 답변할 수 없습니다.'
const UNCONFIRMED = '본문을 확인할 수 없어 답변할 수 없습니다.'
const SUPERSEDING_DOC = 'flowgate.v02.0048.0015-TR'
const OTHER_LINE_DOC = 'flowgate.v02.0048.0013-TR'
const FORM_PARTS = ['qna-window-form', 'qna-window-option', 'qna-window-body-input', 'qna-window-submit', 'qna-window-ai']

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

// Answering needs a body that can be checked: the card line of the document says it has one, it reads, and the document is current.
describe('the window while the body of the document cannot be checked', () => {
  it.each([
    ['an unreadable body', [qnaCardLine(qnaDoc, { bodyState: 'file_not_found' })], UNREADABLE],
    ['no body and no word on its read', [qnaCardLine(qnaDoc, { hasBody: false })], UNCONFIRMED],
    ['a body not sent', [qnaCardLine(qnaDoc, { hasBody: undefined })], UNCONFIRMED],
    ['only another document’s card line', [qnaCardLine(OTHER_LINE_DOC)], UNCONFIRMED],
    ['no card line', [], UNCONFIRMED],
  ])('shows one line instead of the form for %s, and keeps the question, options and answers readable', async (_label, lines, text) => {
    await qnaMountWindows(qnaTarget({ cardDocuments: lines }), [10, 11])
    for (const test of FORM_PARTS) expect(qnaWindowHas(10, test), test).toBe(false)
    expect(qnaWindowText(10, 'qna-window-blocked')).toBe(text)
    expect(qnaWindowText(10, 'qna-window-body')).toBe('어느 범위를 조사할까요?')
    expect(qnaWindowText(10, 'qna-window-doc')).toBe(`문서: ${qnaDoc}`)
    expect(qnaWindowText(10, 'qna-window-options')).toBe('선택지: 코드 품질, 성능')
    expect(qnaModeBadge()).toBeNull()
    // An answered question keeps its answers; nothing to answer, so no line.
    expect(qnaWindowOf(11)!.querySelectorAll('[data-test="qna-window-answer"]')).toHaveLength(1)
    expect(qnaWindowHas(11, 'qna-window-blocked')).toBe(false)
    expect(server.writes()).toEqual([])
  })

  it('answers a question on a blank document whose body was read', async () => {
    await qnaMountWindows(qnaTarget({ cardDocuments: [qnaCardLine(qnaDoc, { hasBody: false, bodyState: 'readable' })] }), [13])
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(true)
    expect(qnaWindowHas(13, 'qna-window-ai')).toBe(true)
    expect(qnaWindowHas(13, 'qna-window-blocked')).toBe(false)
    await qnaWrite(13, '완료 기준입니다')
    await qnaSend(13)
    expect(server.answers().map((request) => request.path)).toEqual([`/api/v1/q/${qnaDoc}/items/13/answers`])
  })

  it('treats a document a later one superseded as history: read only with the reason, no form and no line, reading stays', async () => {
    server.supersededBy = SUPERSEDING_DOC
    await qnaMountWindows(qnaTarget(), [10])
    expect(qnaWindowHas(10, 'qna-window-form')).toBe(false)
    expect(qnaWindowHas(10, 'qna-window-blocked')).toBe(false)
    const mode = qnaModeBadge()!
    expect(mode.textContent).toBe('읽기 전용')
    expect(mode.getAttribute('title')).toBe('이전 문서의 이력이라 답변할 수 없습니다.')
    expect(qnaWindowText(10, 'qna-window-body')).toBe('어느 범위를 조사할까요?')
    expect(qnaWindowText(10, 'qna-window-options')).toBe('선택지: 코드 품질, 성능')
  })

  it('opens the form when the body is read again with the Canvas: the window follows the target', async () => {
    const { wrapper } = await qnaMountWindows(qnaTarget({ cardDocuments: [qnaCardLine(qnaDoc, { hasBody: false })] }), [13])
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(false)
    await wrapper.setProps({ target: qnaTarget() })
    await settle(2)
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(true)
    expect(qnaWindowHas(13, 'qna-window-blocked')).toBe(false)
  })

  // The document read says whether a later document supersedes this one: until it is back as current, nothing is answered.
  it('shows one line and no form while the document read is not back, and opens the form when it is back as current', async () => {
    const release = server.holdNext('document')
    await qnaMountWindows(qnaTarget(), [13])
    for (const test of FORM_PARTS) expect(qnaWindowHas(13, test), test).toBe(false)
    expect(qnaWindowText(13, 'qna-window-blocked')).toBe(UNCONFIRMED)
    expect(qnaWindowText(13, 'qna-window-body')).toBe('완료 기준은?')
    release()
    await settle(3)
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(true)
    expect(qnaWindowHas(13, 'qna-window-blocked')).toBe(false)
    expect(server.writes()).toEqual([])
  })

  it('shows one line after a failed document read until a read again finds the document current', async () => {
    const clock = fakeClock()
    server.failReads('document', serverError())
    const { frames } = await qnaMountWindows(qnaTarget(), [13])
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(false)
    expect(qnaWindowText(13, 'qna-window-blocked')).toBe(UNCONFIRMED)
    expect(qnaWindowText(13, 'qna-window-body')).toBe('완료 기준은?')
    server.failReads('document', null)
    await qnaReceive(frames, clock, 'document_explorer_refresh', { groupId: qnaFlow })
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(true)
    expect(qnaWindowHas(13, 'qna-window-blocked')).toBe(false)
  })

  it('keeps the superseded document read when the AI activity read fails: read only, no form', async () => {
    server.failReads('activity', serverError())
    server.supersededBy = SUPERSEDING_DOC
    await qnaMountWindows(qnaTarget(), [13])
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(false)
    expect(qnaWindowHas(13, 'qna-window-ai')).toBe(false)
    expect(qnaWindowHas(13, 'qna-window-blocked')).toBe(false)
    expect(qnaModeBadge()?.textContent).toBe('읽기 전용')
    expect(qnaWindowText(13, 'qna-window-body')).toBe('완료 기준은?')
  })
})
