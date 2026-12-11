import { beforeEach, describe, expect, it } from 'vitest'
import { serverError } from '@testkit/network/httpErrors'
import { SELECTIONS } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { qnaFlow, qnaQuestion, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaTarget, qnaTargetOfSelection } from '@testkit/seed/features/qna/qnaTargets'
import {
  qnaMountWindows,
  qnaAiPicker,
  qnaFieldOf,
  qnaInWindow,
  qnaIsDisabled,
  qnaModeBadge,
  qnaOptionsOf,
  qnaSend,
  qnaSubmitOf,
  qnaWindowHas,
  qnaWindowOf,
  qnaWrite,
} from '@testkit/seed/features/qna/qnaWindowScreen'
import { settle } from '@testkit/time/settle'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

describe('the window of a Flow that is read only or guarded', () => {
  it('answers in a revision view as in the draft view: no read-only badge, the form and the AI line open', async () => {
    await qnaMountWindows(qnaTarget({ readOnly: 'revision' }), [10, 13])
    expect(qnaModeBadge()).toBeNull()
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(true)
    expect(qnaWindowHas(13, 'qna-window-ai')).toBe(true)
    await qnaWrite(13, '완료 기준')
    expect(qnaIsDisabled(qnaSubmitOf(13))).toBe(false)
    expect(qnaIsDisabled(qnaOptionsOf(10)[0]!)).toBe(false)
    expect(qnaWindowHas(10, 'qna-window-ai')).toBe(true)
    await qnaSend(13)
    expect(server.answers()).toHaveLength(1)
  })

  it('shows an ownership conflict read only with the reason and no form or AI line, and only its own × asks to close it', async () => {
    const { wrapper } = await qnaMountWindows(qnaTarget({ readOnly: 'conflict' }), [13])
    expect(qnaModeBadge()?.textContent).toBe('읽기 전용')
    expect(qnaModeBadge()?.getAttribute('title')).toBe('플로우 소유가 충돌해 읽기 전용입니다.')
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(false)
    expect(qnaWindowHas(13, 'qna-window-ai')).toBe(false)
    qnaWindowOf(13)!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle(2)
    expect(qnaWindowOf(13)).not.toBeNull()
    expect(wrapper.emitted('close')).toBeUndefined()
    qnaWindowOf(13)!.closest('.ui-modeless-panel')!.querySelector<HTMLButtonElement>('[data-modeless-action="close"]')!.click()
    await settle(2)
    expect(wrapper.emitted('close')).toEqual([[13]])
  })

  it('shows an archived Flow read only with its reason and a closed form', async () => {
    await qnaMountWindows(qnaTarget({ readOnly: 'archived' }), [10])
    const reason = '읽기 전용입니다. 보관 상태를 확인하거나 복원한 뒤 변경하세요.'
    expect(qnaModeBadge()?.textContent).toBe('읽기 전용')
    expect(qnaModeBadge()?.getAttribute('title')).toBe(reason)
    expect(qnaWindowHas(10, 'qna-window-form')).toBe(true)
    expect(qnaFieldOf(10).disabled).toBe(true)
    expect(qnaIsDisabled(qnaOptionsOf(10)[0]!)).toBe(true)
    expect(qnaIsDisabled(qnaSubmitOf(10))).toBe(true)
    expect(qnaSubmitOf(10).attributes('title')).toBe(reason)
    expect(qnaIsDisabled(qnaAiPicker(10))).toBe(true)
  })

  it('reads the real conflict and Graph selections the same way', async () => {
    const conflict = qnaTargetOfSelection(SELECTIONS.conflict)
    const graph = qnaTargetOfSelection(SELECTIONS.graph)
    server.threads.set(conflict.docId!, [qnaQuestion({ id: 31, seq: 1, title: 'c', body: '?' })])
    server.threads.set(graph.docId!, [qnaQuestion({ id: 30, seq: 1, title: 'g', body: '?' })])
    await qnaMountWindows(conflict, [31])
    expect(qnaWindowHas(31, 'qna-window-form')).toBe(false)
    const { wrapper } = await qnaMountWindows(graph, [30])
    // Graph draft view: a document feature, answering is open (blank prose keeps the button off).
    expect(qnaIsDisabled(qnaSubmitOf(30))).toBe(true)
    await qnaWrite(30, 'g')
    expect(qnaIsDisabled(qnaSubmitOf(30))).toBe(false)
    await wrapper.setProps({ target: { ...graph, readOnly: 'revision' } })
    await settle(2)
    expect(qnaIsDisabled(qnaSubmitOf(30))).toBe(false)
  })

  it('closes answering from the start while an AI run owns the Flow', async () => {
    server.aiRunning = true
    await qnaMountWindows(qnaTarget(), [13])
    expect(server.activityReads()[0]!.query).toEqual({ group_id: qnaFlow })
    expect(qnaIsDisabled(qnaSubmitOf(13))).toBe(true)
    expect(qnaSubmitOf(13).attributes('title')).toBe('AI 실행 중이라 답변할 수 없습니다.')
  })

  it('shows no answer form for a disposed group', async () => {
    server.disposed = true
    await qnaMountWindows(qnaTarget(), [13])
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(false)
  })

  it('does not block answering when the AI activity read fails, once the document read is back as current', async () => {
    server.failReads('activity', serverError())
    await qnaMountWindows(qnaTarget(), [13])
    await qnaWrite(13, 'x')
    expect(qnaIsDisabled(qnaSubmitOf(13))).toBe(false)
    expect(qnaSubmitOf(13).attributes('title')).toBeUndefined()
    expect(qnaInWindow(13, '[data-test="qna-window-ai"]').exists()).toBe(true)
  })
})
