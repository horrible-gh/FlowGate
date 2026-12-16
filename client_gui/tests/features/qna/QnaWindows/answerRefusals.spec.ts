import { beforeEach, describe, expect, it } from 'vitest'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import type { Reply } from '@testkit/network/apiFake'
import { networkError, serverError } from '@testkit/network/httpErrors'
import { qnaDisposed, qnaDoc, qnaRefusal, qnaRunLocked, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import {
  qnaMountWindows,
  qnaFieldOf,
  qnaIsDisabled,
  qnaSend,
  qnaSubmitOf,
  qnaWindowHas,
  qnaWindowOf,
  qnaWindowText,
  qnaWrite,
} from '@testkit/seed/features/qna/qnaWindowScreen'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

// [case, the server's refusal, the reason shown on the question]
const REFUSALS: [string, Reply, string][] = [
  ['423 AI running', qnaRunLocked(), 'AI 실행 중이라 거절되었습니다. 질문을 다시 읽었습니다.'],
  ['409 disposed', qnaDisposed(), '폐기된 그룹이라 거절되었습니다. 질문을 다시 읽었습니다.'],
  ['403', qnaRefusal(403, 'Insufficient permissions'), '답변할 권한이 없어 거절되었습니다.'],
  ['404', qnaRefusal(404, 'question_item 13 does not exist'), '질문을 찾을 수 없어 거절되었습니다. 질문을 다시 읽었습니다.'],
  ['400', qnaRefusal(400, 'unknown option id'), '답변 내용이 올바르지 않아 거절되었습니다.'],
  ['network', networkError(), '서버에 연결하지 못했습니다.'],
  ['500', serverError('Internal Server Error'), '답변을 보내지 못했습니다.'],
]

describe('a refused answer', () => {
  // A dropped connection starts the connection check, which holds the reads after the answer until it passes.
  it.each(REFUSALS)('%s: shows the reason on that question, keeps the draft and reads the questions again', async (_label, reply, text) => {
    const clock = fakeClock()
    fixedRandom(0)
    await qnaMountWindows(qnaTarget(), [10, 13])
    await qnaWrite(13, '완료 기준')
    server.refuseNext('answer', reply)
    await qnaSend(13)
    await restoreConnection(clock)
    await settle(3)
    expect(qnaWindowText(13, 'qna-window-failure')?.trim()).toBe(text)
    expect(qnaWindowHas(10, 'qna-window-failure')).toBe(false)
    expect(server.answers()).toHaveLength(1)
    expect(server.reads()).toHaveLength(2)
    expect(server.activityReads()).toHaveLength(2)
    expect(qnaWindowOf(13)!.getAttribute('data-state')).toBe('waiting')
    expect(qnaFieldOf(13).value).toBe('완료 기준')
  })

  it('closes answering with its reason when the guard read after a refusal finds the AI run', async () => {
    await qnaMountWindows(qnaTarget(), [13])
    await qnaWrite(13, '완료 기준')
    server.refuseNext('answer', qnaRunLocked())
    server.aiRunning = true
    await qnaSend(13)
    expect(qnaIsDisabled(qnaSubmitOf(13))).toBe(true)
    expect(qnaSubmitOf(13).attributes('title')).toBe('AI 실행 중이라 답변할 수 없습니다.')
  })

  it('closes every answer while one waits for the server, and a second click sends nothing', async () => {
    const release = server.holdNext('answer')
    await qnaMountWindows(qnaTarget(), [10, 13])
    await qnaWrite(13, '완료 기준')
    await qnaSubmitOf(13).trigger('click')
    await settle(3)
    expect(qnaIsDisabled(qnaSubmitOf(13))).toBe(true)
    expect(qnaSubmitOf(10).attributes('title')).toBe('답변을 보내는 중입니다.')
    await qnaSubmitOf(13).trigger('click')
    expect(server.answers()).toHaveLength(1)
    release()
    await settle(3)
    expect(qnaSubmitOf(10).attributes('title')).toBeUndefined()
  })

  it('does not send a saved answer again until the read after it is back', async () => {
    await qnaMountWindows(qnaTarget(), [10, 13])
    const release = server.holdNext('read')
    await qnaWrite(13, '완료 기준')
    await qnaSend(13)
    // Saved on the server; the questions shown are still the read from before the answer.
    expect(server.answers()).toHaveLength(1)
    expect(qnaWindowOf(13)!.getAttribute('data-state')).toBe('waiting')
    expect(qnaIsDisabled(qnaSubmitOf(13))).toBe(true)
    expect(qnaSubmitOf(10).attributes('title')).toBe('답변을 보내는 중입니다.')
    await qnaSubmitOf(13).trigger('click')
    await settle(3)
    expect(server.answers()).toHaveLength(1)
    release()
    await settle(3)
    expect(qnaWindowOf(13)!.getAttribute('data-state')).toBe('answered')
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(false)
    expect(qnaSubmitOf(10).attributes('title')).toBeUndefined()
    expect(server.item(qnaDoc, 13).answers).toHaveLength(1)
  })
})
