import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { qnaDoc, qnaEmptyDoc, qnaFlow, qnaQuestion, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaCardLine, qnaEmptyTarget, qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import {
  qnaMountWindows,
  qnaAiAnswerArrives,
  qnaAiButton,
  qnaAiPicker,
  qnaAiWaiting,
  qnaInWindow,
  qnaIsDisabled,
  qnaReceive,
  qnaRequestAi,
  qnaWindowHas,
  qnaWindowOf,
  qnaWindowText,
} from '@testkit/seed/features/qna/qnaWindowScreen'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

describe('the AI line of an open question', () => {
  it('offers the picker of the project AIs with the default first, and the request button', async () => {
    await qnaMountWindows(qnaTarget(), [10])
    expect(server.providerReads()[0]!.query).toEqual({ project: 'flowgate' })
    const picker = qnaAiPicker(10)
    expect(picker.findAll('option').map((option) => [option.attributes('value'), option.text()])).toEqual([
      ['', '쓸 수 있는 AI 없음'],
      ['p1', 'Claude Opus 5.5'],
      ['p2', 'Codex'],
    ])
    expect((picker.element as HTMLSelectElement).value).toBe('p1')
    expect(picker.attributes('aria-label')).toBe('답변할 AI')
    expect(qnaAiButton(10).text()).toBe('AI 답변 요청')
    expect(qnaIsDisabled(qnaAiButton(10))).toBe(false)
    expect(qnaAiButton(10).attributes('title')).toBeUndefined()
  })

  it('asks the picked AI for that question, reads again, waits for the answer and shows it when it arrives', async () => {
    const clock = fakeClock()
    server.threads.set(qnaEmptyDoc, [qnaQuestion({ id: 31, seq: 1, body: '완료 기준은?', asker_kind: 'human' })])
    const { frames } = await qnaMountWindows(qnaEmptyTarget(), [31])
    await qnaAiPicker(31).setValue('p2')
    const before = apiFake.requests.length
    await qnaRequestAi(31)
    expect(server.aiRequests()).toHaveLength(1)
    expect(server.aiRequests()[0]).toMatchObject({ method: 'POST', path: `/api/v1/q/${qnaEmptyDoc}/items/31/answers/ai-request`, body: { provider_id: 'p2' } })
    // The request first, then the questions, the AI run and the document read again.
    const after = apiFake.sequence().slice(before)
    expect(after[0]).toBe(`POST /api/v1/q/${qnaEmptyDoc}/items/31/answers/ai-request`)
    expect(after.slice(1).sort()).toEqual(['GET /api/v1/ai-invoke/active', `GET /api/v1/documents/${qnaEmptyDoc}`, `GET /api/v1/q/${qnaEmptyDoc}`])
    expect(qnaWindowOf(31)!.getAttribute('data-state')).toBe('open')
    expect(qnaAiWaiting(31).text()).toBe('AI 답변 대기 중')
    // The run owns the Flow: asking an AI again waits for it.
    expect(qnaIsDisabled(qnaAiButton(31))).toBe(true)
    expect(qnaAiButton(31).attributes('title')).toBe('AI 실행 중이라 AI 답변을 요청할 수 없습니다.')
    await qnaAiAnswerArrives(server, frames, clock, qnaEmptyDoc, '테스트 통과가 완료 기준입니다.')
    expect(qnaWindowOf(31)!.getAttribute('data-state')).toBe('answered')
    expect(qnaAiWaiting(31).exists()).toBe(false)
    const answer = qnaInWindow(31, '[data-test="qna-window-answer"]')
    expect(answer.get('.inspector-qna-text').text()).toBe('테스트 통과가 완료 기준입니다.')
    expect(answer.attributes('data-side')).toBe('ai')
    expect(qnaInWindow(31, '[data-test="qna-window-answer-side"]').text()).toBe('답: AI · Codex')
    expect(qnaWindowHas(31, 'qna-window-form')).toBe(false)
  })

  it('asks the project default AI when none was picked', async () => {
    await qnaMountWindows(qnaTarget(), [10])
    await qnaRequestAi(10)
    expect(server.aiRequests()).toHaveLength(1)
    expect(server.aiRequests()[0]).toMatchObject({ path: `/api/v1/q/${qnaDoc}/items/10/answers/ai-request`, body: { provider_id: 'p1' } })
  })

  it('takes the waiting chip away when the run ends without an answer', async () => {
    const clock = fakeClock()
    const { frames } = await qnaMountWindows(qnaTarget(), [10])
    await qnaRequestAi(10)
    expect(qnaAiWaiting(10).exists()).toBe(true)
    server.endAiRun()
    await qnaReceive(frames, clock, 'ai_invoke_finished', { groupId: qnaFlow, docId: qnaDoc })
    expect(qnaAiWaiting(10).exists()).toBe(false)
    // Asked by an AI, the question waits for the user before and after: the request moves nothing else.
    expect(qnaWindowOf(10)!.getAttribute('data-state')).toBe('waiting')
    expect(qnaIsDisabled(qnaAiButton(10))).toBe(false)
  })

  it('shows the request on its way on the button, and a second press sends nothing', async () => {
    const release = server.holdNext('ai')
    await qnaMountWindows(qnaTarget(), [10])
    await qnaAiButton(10).trigger('click')
    await settle(3)
    expect(qnaIsDisabled(qnaAiButton(10))).toBe(true)
    expect(qnaAiButton(10).attributes('title')).toBe('AI 답변을 요청하는 중입니다.')
    await qnaAiButton(10).trigger('click')
    expect(server.aiRequests()).toHaveLength(1)
    release()
    await settle(3)
    expect(qnaAiWaiting(10).exists()).toBe(true)
  })

  it('closes the picker and the button with the reason for a project without an AI', async () => {
    server.providers = []
    server.defaultProviderId = null
    await qnaMountWindows(qnaTarget(), [10])
    const picker = qnaAiPicker(10)
    expect(qnaIsDisabled(picker)).toBe(true)
    expect(picker.findAll('option').map((option) => option.text())).toEqual(['쓸 수 있는 AI 없음'])
    expect(qnaIsDisabled(qnaAiButton(10))).toBe(true)
    expect(qnaAiButton(10).attributes('title')).toBe('쓸 수 있는 AI가 없습니다.')
    await qnaAiButton(10).trigger('click')
    expect(server.aiRequests()).toEqual([])
  })

  it('offers no AI line while the body cannot be checked, and says why in one line', async () => {
    await qnaMountWindows(qnaTarget({ cardDocuments: [qnaCardLine(qnaDoc, { hasBody: false })] }), [10])
    expect(qnaWindowHas(10, 'qna-window-ai')).toBe(false)
    expect(qnaWindowText(10, 'qna-window-blocked')).toBe('본문을 확인할 수 없어 답변할 수 없습니다.')
    expect(server.aiRequests()).toEqual([])
  })

  it.each([
    ['en', 'Ask an AI', 'Answering AI'],
    ['ja', 'AI に回答を依頼', '回答する AI'],
  ] as const)('words the AI line in %s', async (locale, button, label) => {
    await qnaMountWindows(qnaTarget(), [10], locale)
    expect(qnaAiButton(10).text()).toBe(button)
    expect(qnaAiPicker(10).attributes('aria-label')).toBe(label)
  })
})
