import { beforeEach, describe, expect, it } from 'vitest'
import { qnaMountTab, qnaAskInput, qnaAskValue, qnaItemEl, qnaOpenWindow, qnaOrder } from '@testkit/seed/features/designer/inspector/features/qna/qnaTabScreen'
import { qnaDisposed, qnaDoc, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaEmptyTarget, qnaOtherTarget, qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import {
  qnaAiButton,
  qnaAiPicker,
  qnaAiWaiting,
  qnaCloseWindow,
  qnaFieldOf,
  qnaRequestAi,
  qnaSend,
  qnaSubmitOf,
  qnaWindowHas,
  qnaWindowIds,
  qnaWindowOf,
  qnaWindowText,
  qnaWrite,
} from '@testkit/seed/features/qna/qnaWindowScreen'
import { settle } from '@testkit/time/settle'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

// A window belongs to the Frame's window host, not to the tab: it keeps its document whatever is selected.
describe('the question windows opened from the tab', () => {
  it('keeps the one window when the same question is opened again', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    await qnaOpenWindow(wrapper, 10)
    await qnaOpenWindow(wrapper, 11)
    await qnaItemEl(wrapper, 10).get('[data-test="qna-open"]').trigger('click')
    await settle(3)
    expect(qnaWindowIds()).toEqual(['10', '11'])
  })

  it('closes only by its own ×, and a Node change and Esc keep it on its document', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget({ readOnly: 'conflict' }))
    await qnaOpenWindow(wrapper, 13)
    await qnaCloseWindow(13)
    expect(qnaWindowOf(13)).toBeNull()
    await qnaOpenWindow(wrapper, 10)
    await wrapper.setProps({ target: qnaOtherTarget({ readOnly: 'conflict' }) })
    await settle(3)
    expect(qnaOrder(wrapper)).toEqual([[20, 'waiting']])
    expect(qnaWindowIds()).toEqual(['10'])
    expect(qnaWindowText(10, 'qna-window-doc')).toBe(`문서: ${qnaDoc}`)
    expect(qnaWindowText(10, 'qna-window-body')).toBe('어느 범위를 조사할까요?')
    qnaWindowOf(10)!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle(2)
    expect(qnaWindowOf(10)).not.toBeNull()
    await qnaCloseWindow(10)
    expect(qnaWindowIds()).toEqual([])
  })

  it('keeps the unsent draft with its open window across Node changes, sends it to its own document, and drops it with the window', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    await qnaOpenWindow(wrapper, 13)
    await qnaWrite(13, '초안')
    await wrapper.setProps({ target: qnaOtherTarget() })
    await settle(3)
    expect(qnaFieldOf(13).value).toBe('초안')
    await qnaSend(13)
    expect(server.answers()).toHaveLength(1)
    expect(server.answers()[0]).toMatchObject({ path: `/api/v1/q/${qnaDoc}/items/13/answers`, body: { body: '초안' } })
    await wrapper.setProps({ target: qnaTarget() })
    await settle(3)
    await qnaOpenWindow(wrapper, 12)
    await qnaWrite(12, '다른 초안')
    await qnaCloseWindow(12)
    await qnaOpenWindow(wrapper, 12)
    expect(qnaFieldOf(12).value).toBe('')
  })

  it('does not show a late refusal of the previous Node on the new one', async () => {
    const release = server.holdNext('answer')
    const { wrapper } = await qnaMountTab(qnaTarget())
    await qnaOpenWindow(wrapper, 13)
    await qnaWrite(13, '완료 기준')
    await qnaSubmitOf(13).trigger('click')
    await settle(3)
    await wrapper.setProps({ target: qnaOtherTarget() })
    await settle(3)
    release(qnaDisposed())
    await settle(3)
    expect(qnaOrder(wrapper)).toEqual([[20, 'waiting']])
    await qnaOpenWindow(wrapper, 20)
    expect(qnaWindowHas(20, 'qna-window-failure')).toBe(false)
    // The window the answer was sent from stays on its document and shows the refusal there.
    expect(qnaWindowHas(13, 'qna-window-failure')).toBe(true)
  })

  it('keeps the unsent question with its document, and an AI pick with its open window until the window closes', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    await qnaAskInput(wrapper).setValue('쓰던 질문')
    await qnaOpenWindow(wrapper, 10)
    await qnaAiPicker(10).setValue('p2')
    await wrapper.setProps({ target: qnaEmptyTarget() })
    await settle(3)
    expect(qnaAskValue(wrapper)).toBe('')
    expect((qnaAiPicker(10).element as HTMLSelectElement).value).toBe('p2')
    await wrapper.setProps({ target: qnaTarget() })
    await settle(3)
    await qnaCloseWindow(10)
    await qnaOpenWindow(wrapper, 10)
    expect((qnaAiPicker(10).element as HTMLSelectElement).value).toBe('p1')
  })

  // The AI line is the window's only; the list line keeps its waiting mark.
  it('carries the AI line and the waiting chip in the window, while the list line has no AI line and says it waits', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    expect(qnaItemEl(wrapper, 10).find('[data-test="qna-ai"]').exists()).toBe(false)
    expect(qnaItemEl(wrapper, 10).find('[data-test="qna-ai-request"]').exists()).toBe(false)
    await qnaOpenWindow(wrapper, 10)
    expect(qnaAiButton(10).text()).toBe('AI 답변 요청')
    await qnaRequestAi(10)
    expect(server.aiRequests()).toHaveLength(1)
    expect(server.aiRequests()[0]).toMatchObject({ path: `/api/v1/q/${qnaDoc}/items/10/answers/ai-request`, body: { provider_id: 'p1' } })
    expect(qnaAiWaiting(10).text()).toBe('AI 답변 대기 중')
    expect(qnaItemEl(wrapper, 10).attributes('data-awaiting')).toBe('true')
  })
})
