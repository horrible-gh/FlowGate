import { beforeEach, describe, expect, it } from 'vitest'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import type { Reply } from '@testkit/network/apiFake'
import { networkError } from '@testkit/network/httpErrors'
import {
  qnaMountTab,
  qnaAsk,
  qnaAskButton,
  qnaAskFailure,
  qnaAskInput,
  qnaAskValue,
  qnaIds,
  qnaOpenWindow,
  qnaOrder,
} from '@testkit/seed/features/designer/inspector/features/qna/qnaTabScreen'
import { qnaDisposed, qnaDoc, qnaFlow, qnaRefusal, qnaRunLocked, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaEmptyTarget, qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaAiButton, qnaIconView, qnaIsDisabled, qnaReceive, qnaWindowHas } from '@testkit/seed/features/qna/qnaWindowScreen'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

// [case, the server's refusal, the reason in the tooltip of the red icon]
const REFUSALS: [string, Reply, string][] = [
  ['423 AI run', qnaRunLocked(), 'AI 실행 중이라 질문이 거절되었습니다.'],
  ['409 disposed', qnaDisposed(), '폐기된 그룹이라 질문이 거절되었습니다.'],
  ['403', qnaRefusal(403, 'perm_document_create required'), '질문할 권한이 없어 거절되었습니다.'],
  ['404', qnaRefusal(404, 'Document does not exist'), '문서를 찾을 수 없어 질문이 거절되었습니다.'],
  ['400 conversation document', qnaRefusal(400, 'This is a conversation (CH) document'), '질문 내용이 올바르지 않아 거절되었습니다.'],
  ['network', networkError(), '서버에 연결하지 못했습니다.'],
  ['500', qnaRefusal(500, 'boom'), '질문을 등록하지 못했습니다.'],
]

describe('a refused question', () => {
  // A dropped connection starts the connection check, which holds the reads after the question until it passes.
  it.each(REFUSALS)('%s: stores nothing, keeps the text, and tells why in the tooltip of a red icon', async (_label, reply, text) => {
    const clock = fakeClock()
    fixedRandom(0)
    server.refuseNext('ask', reply)
    const { wrapper } = await qnaMountTab(qnaEmptyTarget())
    await qnaAsk(wrapper, '질문')
    await restoreConnection(clock)
    await settle(3)
    expect(server.aiRequests()).toEqual([])
    expect(qnaIconView(qnaAskFailure(wrapper))).toEqual({ role: 'img', focusable: '0', name: '질문 등록 실패', description: text, text: '' })
    expect(qnaAskFailure(wrapper).element.parentElement?.getAttribute('data-test')).toBe('qna-ask')
    // No sentence in the tab: the reason is only the tooltip.
    expect(wrapper.get('[data-test="inspector-qna"]').text()).not.toContain(text)
    expect(wrapper.find('[data-test="inspector-reason"]').exists()).toBe(false)
    expect(qnaAskValue(wrapper)).toBe('질문')
    expect(qnaIds(wrapper)).toEqual([])
    // The questions are read again after the refusal as well.
    expect(server.asks()).toHaveLength(1)
    expect(server.reads()).toHaveLength(2)
  })

  it.each([
    ['en', 'Question not registered', 'The question was refused because an AI run is in progress.'],
    ['ja', '質問の登録に失敗', 'AI 実行中のため質問が拒否されました。'],
  ] as const)('words the icon name and the tooltip in %s', async (locale, name, description) => {
    server.refuseNext('ask', qnaRunLocked())
    const { wrapper } = await qnaMountTab(qnaEmptyTarget(), locale)
    await qnaAsk(wrapper, '질문')
    expect([qnaIconView(qnaAskFailure(wrapper)).name, qnaIconView(qnaAskFailure(wrapper)).description]).toEqual([name, description])
  })

  it('clears the last refusal with the next question', async () => {
    server.refuseNext('ask', qnaRefusal(403, 'perm_document_create required'))
    const { wrapper } = await qnaMountTab(qnaEmptyTarget())
    await qnaAsk(wrapper, '질문')
    expect(qnaAskFailure(wrapper).exists()).toBe(true)
    await qnaAsk(wrapper, '질문')
    expect(qnaAskFailure(wrapper).exists()).toBe(false)
    expect(qnaIds(wrapper)).toEqual([31])
  })

  it('does not show a late refusal of the previous Node on the new one', async () => {
    const release = server.holdNext('ask')
    const { wrapper } = await qnaMountTab(qnaTarget())
    await qnaAskInput(wrapper).setValue('질문')
    await qnaAskButton(wrapper).trigger('click')
    await settle(3)
    await wrapper.setProps({ target: qnaEmptyTarget() })
    await settle(3)
    release(qnaRefusal(403, 'perm_document_create required'))
    await settle(3)
    expect(qnaAskFailure(wrapper).exists()).toBe(false)
  })
})

describe('asking and requesting when they are closed', () => {
  it.each([['ownership conflict', { readOnly: 'conflict' as const }]])('%s: shows the questions with no question line, answer form or AI line', async (_label, fields) => {
    const { wrapper } = await qnaMountTab(qnaTarget(fields))
    expect(qnaOrder(wrapper)).toHaveLength(4)
    expect(wrapper.find('[data-test="qna-ask"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('읽기 전용입니다')
    await qnaOpenWindow(wrapper, 13)
    await qnaOpenWindow(wrapper, 10)
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(false)
    expect(qnaWindowHas(10, 'qna-window-ai')).toBe(false)
    // No reason sentence either: the line of the body check is the window's only.
    expect(qnaWindowHas(13, 'qna-window-blocked')).toBe(false)
    expect(server.writes()).toEqual([])
  })

  it.each([
    ['ownership conflict', { readOnly: 'conflict' as const }, false],
    ['a disposed group', {}, true],
  ])('shows neither the question line nor the AI line for %s', async (_label, fields, dispose) => {
    server.disposed = dispose
    const { wrapper } = await qnaMountTab(qnaTarget(fields))
    expect(qnaIds(wrapper)).toEqual([10, 13, 12, 11])
    expect(wrapper.find('[data-test="qna-ask"]').exists()).toBe(false)
    await qnaOpenWindow(wrapper, 10)
    expect(qnaWindowHas(10, 'qna-window-ai')).toBe(false)
    expect(qnaWindowHas(10, 'qna-window-ai-provider')).toBe(false)
  })

  it('asks and requests in a revision view as in the draft view', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget({ readOnly: 'revision' }))
    expect(qnaIsDisabled(qnaAskInput(wrapper))).toBe(false)
    expect(qnaAskButton(wrapper).attributes('title')).toBe('질문 등록')
    await qnaOpenWindow(wrapper, 10)
    expect(qnaIsDisabled(qnaAiButton(10))).toBe(false)
  })

  it('closes asking and requesting while an AI run owns the Flow, and opens both when the run finishes', async () => {
    const clock = fakeClock()
    server.aiRunning = true
    const { wrapper, frames } = await qnaMountTab(qnaTarget())
    await qnaOpenWindow(wrapper, 10)
    expect(qnaIsDisabled(qnaAskInput(wrapper))).toBe(true)
    expect(qnaAskButton(wrapper).attributes('title')).toBe('AI 실행 중이라 질문할 수 없습니다.')
    expect(qnaIsDisabled(qnaAiButton(10))).toBe(true)
    expect(qnaAiButton(10).attributes('title')).toBe('AI 실행 중이라 AI 답변을 요청할 수 없습니다.')
    server.aiRunning = false
    await qnaReceive(frames, clock, 'ai_invoke_finished', { groupId: qnaFlow, docId: qnaDoc })
    expect(qnaIsDisabled(qnaAskInput(wrapper))).toBe(false)
    expect(qnaAskButton(wrapper).attributes('title')).toBe('질문 등록')
    expect(qnaIsDisabled(qnaAiButton(10))).toBe(false)
  })
})
