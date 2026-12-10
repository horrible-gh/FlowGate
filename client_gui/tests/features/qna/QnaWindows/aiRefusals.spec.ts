import { beforeEach, describe, expect, it } from 'vitest'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import type { Reply } from '@testkit/network/apiFake'
import { networkError } from '@testkit/network/httpErrors'
import { qnaAdmission, qnaDisposed, qnaRefusal, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaMountWindows, qnaAiButton, qnaAiFailure, qnaAiWaiting, qnaIconView, qnaIsDisabled, qnaRequestAi, qnaWindowOf } from '@testkit/seed/features/qna/qnaWindowScreen'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

// [case, the server's refusal, the reason in the tooltip of the amber icon]
const REFUSALS: [string, Reply, string][] = [
  ['409 no enabled provider', qnaAdmission('no_enabled_provider'), '쓸 수 있는 AI가 없어 AI 답변을 요청하지 못했습니다.'],
  ['409 run in progress', qnaAdmission('run_in_progress'), '다른 AI 실행 중이라 AI 답변 요청이 거절되었습니다.'],
  ['409 disposed', qnaDisposed(), '폐기된 그룹이라 AI 답변 요청이 거절되었습니다.'],
  ['403', qnaRefusal(403, 'perm_document_create required'), 'AI 답변을 요청할 권한이 없어 거절되었습니다.'],
  ['404', qnaRefusal(404, 'question_item does not belong'), '질문을 찾을 수 없어 AI 답변 요청이 거절되었습니다.'],
  ['network', networkError(), '서버에 연결하지 못해 AI 답변을 요청하지 못했습니다.'],
  ['409 another code', qnaAdmission('worktree_unavailable'), 'AI 답변을 요청하지 못했습니다.'],
]

describe('a refused AI answer request', () => {
  // A dropped connection starts the connection check, which holds the reads after the request until it passes.
  it.each(REFUSALS)('%s: leaves the question as it was and tells why in the tooltip of an icon beside the button', async (_label, reply, text) => {
    const clock = fakeClock()
    fixedRandom(0)
    server.refuseNext('ai', reply)
    await qnaMountWindows(qnaTarget(), [10])
    await qnaRequestAi(10)
    await restoreConnection(clock)
    await settle(3)
    // Asked by an AI, the question stays waiting for the user, with no answer and nothing awaited.
    expect(qnaWindowOf(10)!.getAttribute('data-state')).toBe('waiting')
    expect(qnaAiWaiting(10).exists()).toBe(false)
    expect(qnaIconView(qnaAiFailure(10))).toEqual({ role: 'img', focusable: '0', name: 'AI 답변 요청 실패', description: text, text: '' })
    expect(qnaWindowOf(10)!.textContent).not.toContain(text)
    // The questions are read again after the refusal as well, and the button opens again.
    expect(server.aiRequests()).toHaveLength(1)
    expect(server.reads()).toHaveLength(2)
    expect(qnaIsDisabled(qnaAiButton(10))).toBe(false)
  })

  it('clears the last refusal with the next request', async () => {
    server.refuseNext('ai', qnaRefusal(403, 'perm_document_create required'))
    await qnaMountWindows(qnaTarget(), [10])
    await qnaRequestAi(10)
    expect(qnaAiFailure(10).exists()).toBe(true)
    await qnaRequestAi(10)
    expect(qnaAiFailure(10).exists()).toBe(false)
    expect(qnaAiWaiting(10).exists()).toBe(true)
    expect(server.aiRequests()).toHaveLength(2)
  })
})
