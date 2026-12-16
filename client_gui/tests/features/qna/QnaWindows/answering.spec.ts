import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { qnaDoc, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import {
  qnaMountWindows,
  qnaFieldOf,
  qnaInWindow,
  qnaIsDisabled,
  qnaModeBadge,
  qnaOptionsOf,
  qnaSend,
  qnaSubmitOf,
  qnaWindowHas,
  qnaWindowOf,
  qnaWindowText,
  qnaWrite,
} from '@testkit/seed/features/qna/qnaWindowScreen'

/** The three reads that follow every write, in a fixed order. */
const READS_AFTER_WRITE = ['GET /api/v1/ai-invoke/active', `GET /api/v1/documents/${qnaDoc}`, `GET /api/v1/q/${qnaDoc}`]

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

describe('answering in the window', () => {
  it('keeps the button closed for blank prose, sends trimmed prose, then reads the questions and the guard again', async () => {
    await qnaMountWindows(qnaTarget(), [13])
    expect(qnaIsDisabled(qnaSubmitOf(13))).toBe(true)
    await qnaWrite(13, '   ')
    expect(qnaIsDisabled(qnaSubmitOf(13))).toBe(true)
    await qnaWrite(13, '  테스트 통과가 완료 기준입니다. ')
    expect(qnaIsDisabled(qnaSubmitOf(13))).toBe(false)
    const before = apiFake.requests.length
    await qnaSend(13)
    expect(server.answers()).toHaveLength(1)
    expect(server.answers()[0]).toMatchObject({
      method: 'POST',
      path: `/api/v1/q/${qnaDoc}/items/13/answers`,
      body: { body: '테스트 통과가 완료 기준입니다.', author_kind: 'human', selected_option_ids: [] },
    })
    // The answer first, then the questions, the AI run and the document read again.
    const after = apiFake.sequence().slice(before)
    expect(after[0]).toBe(`POST /api/v1/q/${qnaDoc}/items/13/answers`)
    expect(after.slice(1).sort()).toEqual(READS_AFTER_WRITE)
    expect(server.reads()).toHaveLength(2)
    expect(server.activityReads()).toHaveLength(2)
    expect(server.documentReads()).toHaveLength(2)
    expect(qnaWindowOf(13)!.getAttribute('data-state')).toBe('answered')
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(false)
    expect(qnaWindowOf(13)!.querySelector('[data-test="qna-window-answer"] .inspector-qna-text')?.textContent).toBe('테스트 통과가 완료 기준입니다.')
  })

  it('sends a picked option alone, takes a pick back when picked again, and shows the pick in the answer', async () => {
    await qnaMountWindows(qnaTarget(), [10])
    await qnaOptionsOf(10)[1]!.trigger('click')
    expect(qnaOptionsOf(10)[1]!.attributes('aria-pressed')).toBe('true')
    await qnaOptionsOf(10)[1]!.trigger('click')
    expect(qnaOptionsOf(10)[1]!.attributes('aria-pressed')).toBe('false')
    expect(qnaIsDisabled(qnaSubmitOf(10))).toBe(true)
    await qnaOptionsOf(10)[0]!.trigger('click')
    expect(qnaIsDisabled(qnaSubmitOf(10))).toBe(false)
    await qnaSend(10)
    expect(server.answers()[0]!.body).toEqual({ body: '', author_kind: 'human', selected_option_ids: ['o1'] })
    const answer = qnaWindowOf(10)!.querySelector('[data-test="qna-window-answer"]')!
    expect(answer.textContent).toContain('선택: 코드 품질')
    expect(answer.querySelector('.inspector-qna-text')?.textContent).toBe('코드 품질')
  })

  it('sends an option and prose together', async () => {
    await qnaMountWindows(qnaTarget(), [10])
    await qnaOptionsOf(10)[1]!.trigger('click')
    await qnaWrite(10, '응답 시간 위주')
    await qnaSend(10)
    expect(server.answers()).toHaveLength(1)
    expect(server.answers()[0]!.body).toEqual({ body: '응답 시간 위주', author_kind: 'human', selected_option_ids: ['o2'] })
  })

  it('reaches the server from the window and closes the form, with no read-only badge', async () => {
    await qnaMountWindows(qnaTarget(), [13])
    await qnaInWindow(13, 'textarea[data-test="qna-window-body-input"]').setValue(' 창에서 답변 ')
    expect(qnaFieldOf(13).value).toBe(' 창에서 답변 ')
    await qnaSend(13)
    expect(server.answers()).toHaveLength(1)
    expect(server.answers()[0]).toMatchObject({ path: `/api/v1/q/${qnaDoc}/items/13/answers`, body: { body: '창에서 답변', author_kind: 'human', selected_option_ids: [] } })
    expect(qnaWindowOf(13)!.getAttribute('data-state')).toBe('answered')
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(false)
    expect(qnaWindowText(13, 'qna-window-state')).toBe('완료')
    expect(qnaModeBadge()).toBeNull()
  })
})
