import { beforeEach, describe, expect, it } from 'vitest'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { QNA_EVENTS, QNA_GUARD_EVENTS, QNA_RUN_EVENTS } from '@/features/qna/useQna'
import { qnaMountTab, qnaItemEl, qnaOpenWindow, qnaOrder } from '@testkit/seed/features/designer/inspector/features/qna/qnaTabScreen'
import { qnaAnswer, qnaFlow, qnaDoc, qnaOtherDoc, qnaQuestion, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaOtherTarget, qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaReceive, qnaSubmitOf, qnaWindowHas, qnaWindowText } from '@testkit/seed/features/qna/qnaWindowScreen'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

describe('the tab following the server events', () => {
  it('listens to the Q&A events, the run events and the guard events only', async () => {
    const { frames } = await qnaMountTab(qnaTarget())
    const [connection] = frames.connections()
    for (const event of [...QNA_EVENTS, ...QNA_RUN_EVENTS, ...QNA_GUARD_EVENTS]) expect(frames.listened(connection!, event), event).toBeGreaterThan(0)
    expect(frames.listened(connection!, 'test_run_started')).toBe(0)
    expect(frames.listened(connection!, 'doc_review_status_changed')).toBe(0)
  })

  it('reads again when a question is registered on the document, and not for another document', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await qnaMountTab(qnaTarget())
    server.thread(qnaOtherDoc).push(qnaQuestion({ id: 21, seq: 2, title: 'x', body: 'x' }))
    await qnaReceive(frames, clock, 'qna_q_registered', { docId: qnaOtherDoc, payload: { doc_id: qnaOtherDoc, titles: ['x'] } })
    expect(server.reads()).toHaveLength(1)
    server.thread().push(qnaQuestion({ id: 14, seq: 5, title: '새 질문', body: '새로 묻습니다.' }))
    await qnaReceive(frames, clock, 'qna_q_registered', { docId: qnaDoc, payload: { doc_id: qnaDoc, project_id: 'flowgate', titles: ['새 질문'] } })
    expect(server.reads()).toHaveLength(2)
    expect(qnaItemEl(wrapper, 14).attributes('data-state')).toBe('waiting')
  })

  it('reads again when another tab answered, and the question becomes answered', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await qnaMountTab(qnaTarget())
    server.item(qnaDoc, 13).answers.push(qnaAnswer({ id: 50, body: '다른 탭 답변', author_kind: 'ai', author_provider: { ai_run_id: 'r9', ai_provider_name: 'Codex' } }))
    await qnaReceive(frames, clock, 'qna_answer_registered', { docId: qnaDoc, payload: { doc_id: qnaDoc, item_id: 13, unanswered_count: 1 } })
    expect(server.reads()).toHaveLength(2)
    expect(qnaItemEl(wrapper, 13).attributes('data-state')).toBe('answered')
    await qnaOpenWindow(wrapper, 13)
    expect(qnaWindowText(13, 'qna-window-answer-side')).toBe('답: AI · Codex')
  })

  it('ends a question in its open window while another Node is selected, on a run event of its Flow only', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await qnaMountTab(qnaTarget())
    await qnaOpenWindow(wrapper, 13)
    await wrapper.setProps({ target: qnaOtherTarget() })
    await settle(3)
    server.item(qnaDoc, 13).ended = true
    await qnaReceive(frames, clock, 'graph_node_state_changed', { groupId: 'flowgate.v02.0049' })
    expect(qnaWindowText(13, 'qna-window-state')).toBe('미답변')
    // A result bound to a card is told with that document's id.
    await qnaReceive(frames, clock, 'graph_node_state_changed', { groupId: qnaFlow, docId: 'flowgate.v02.0048.0020-TR' })
    expect(qnaWindowText(13, 'qna-window-state')).toBe('완료')
    expect(qnaWindowHas(13, 'qna-window-form')).toBe(false)
  })

  it('follows the default rule for a Q&A frame without a document id: the target Flow reads again, another Flow does not', async () => {
    const clock = fakeClock()
    const { frames } = await qnaMountTab(qnaTarget())
    await qnaReceive(frames, clock, 'qna_q_registered', { groupId: 'flowgate.v02.0049' })
    expect(server.reads()).toHaveLength(1)
    await qnaReceive(frames, clock, 'qna_q_registered', { groupId: qnaFlow })
    expect(server.reads()).toHaveLength(2)
  })

  it('reads the guard again when an AI run of the Flow starts and finishes, and not for another Flow', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await qnaMountTab(qnaTarget())
    await qnaOpenWindow(wrapper, 13)
    server.aiRunning = true
    await qnaReceive(frames, clock, 'ai_invoke_started', { groupId: qnaFlow, docId: qnaOtherDoc })
    expect(qnaSubmitOf(13).attributes('title')).toBe('AI 실행 중이라 답변할 수 없습니다.')
    expect(server.reads()).toHaveLength(1)
    server.aiRunning = false
    await qnaReceive(frames, clock, 'ai_invoke_finished', { groupId: qnaFlow, docId: qnaOtherDoc })
    expect(qnaSubmitOf(13).attributes('title')).toBeUndefined()
    const before = server.activityReads().length
    await qnaReceive(frames, clock, 'ai_invoke_started', { groupId: 'flowgate.v02.0049', docId: 'flowgate.v02.0049.0007-TS' })
    expect(server.activityReads()).toHaveLength(before)
  })

  it('reads the questions again after a reconnect', async () => {
    const clock = fakeClock()
    const { frames } = await qnaMountTab(qnaTarget())
    frames.reconnect()
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    expect(server.reads()).toHaveLength(2)
  })

  it('reads the questions of another Node and never lets the slow read of the previous one replace them', async () => {
    const release = server.holdNext('read')
    const { wrapper } = await qnaMountTab(qnaTarget())
    await wrapper.setProps({ target: qnaOtherTarget() })
    await settle(3)
    expect(qnaOrder(wrapper)).toEqual([[20, 'waiting']])
    release()
    await settle(3)
    expect(qnaOrder(wrapper)).toEqual([[20, 'waiting']])
  })
})
