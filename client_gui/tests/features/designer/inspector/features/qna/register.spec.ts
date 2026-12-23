import { beforeEach, describe, expect, it } from 'vitest'
import { SELECTIONS } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  qnaMountFrame,
  qnaAsk,
  qnaIds,
  qnaItemEl,
  qnaOpenTab,
  qnaOpenWindow,
  qnaOrder,
  qnaTabLabels,
} from '@testkit/seed/features/designer/inspector/features/qna/qnaTabScreen'
import { qnaAnswer, qnaDoc, qnaOtherDoc, qnaQuestion, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaOtherSelection, qnaPlacedDoc, qnaPlacedSelection, qnaSelection } from '@testkit/seed/features/qna/qnaTargets'
import { qnaAiAnswerArrives, qnaInWindow, qnaReceive, qnaRequestAi, qnaSend, qnaWindowText, qnaAiWaiting, qnaWrite } from '@testkit/seed/features/qna/qnaWindowScreen'
import { serverError } from '@testkit/network/httpErrors'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

describe('the Q&A tab in the Frame', () => {
  it('carries the number of questions without an answer, whoever asked them', async () => {
    const { wrapper } = await qnaMountFrame(SELECTIONS.sequence)
    expect(qnaTabLabels(wrapper)).toContain('Q&A (3)')
    await qnaOpenTab(wrapper)
    expect(wrapper.find('[data-test="inspector-qna"]').exists()).toBe(true)
    expect(qnaOrder(wrapper).map(([id]) => id)).toEqual([10, 13, 12, 11])
  })

  it('shows no number when every question is answered', async () => {
    server.threads.set(qnaDoc, [server.item(qnaDoc, 11)])
    const { wrapper } = await qnaMountFrame(SELECTIONS.sequence)
    expect(qnaTabLabels(wrapper)).toContain('Q&A')
    expect(qnaTabLabels(wrapper).some((label) => /^Q&A \(/.test(label))).toBe(false)
  })

  it('lowers the number when a question is answered in the tab and raises it again on a Q&A event', async () => {
    const clock = fakeClock()
    // The card line of the Node says its document has a body, which answering needs.
    const { wrapper, frames } = await qnaMountFrame(qnaSelection())
    await qnaOpenTab(wrapper)
    await qnaOpenWindow(wrapper, 13)
    await qnaWrite(13, '완료 기준')
    await qnaSend(13)
    // The answer posts qna_answer_registered to the user's tabs; the number reads again on it.
    await qnaReceive(frames, clock, 'qna_answer_registered', { docId: qnaDoc, payload: { doc_id: qnaDoc, item_id: 13, unanswered_count: 2 } })
    expect(qnaTabLabels(wrapper)).toContain('Q&A (2)')
    server.thread().push(qnaQuestion({ id: 15, seq: 6, title: 'n', body: 'n' }))
    await qnaReceive(frames, clock, 'qna_q_registered', { docId: qnaDoc, payload: { doc_id: qnaDoc } })
    expect(qnaTabLabels(wrapper)).toContain('Q&A (3)')
  })

  // The card stands on its instruction, which has no question; the question is on its report.
  it('counts and lists the question on the report of a card whose instruction has none', async () => {
    const report = qnaPlacedDoc.replace('0009-T', '0010-TR')
    server.threads.set(report, [qnaQuestion({ id: 40, seq: 1 }), qnaQuestion({ id: 41, seq: 2, answers: [qnaAnswer()] })])
    const { wrapper } = await qnaMountFrame(qnaPlacedSelection())
    expect(qnaTabLabels(wrapper)).toContain('Q&A (1)')
    await qnaOpenTab(wrapper)
    expect(qnaOrder(wrapper)).toEqual([[40, 'waiting'], [41, 'answered']])
  })

  it('keeps the number equal to the unanswered lines when only one of the card’s documents announces a change', async () => {
    const clock = fakeClock()
    const report = qnaPlacedDoc.replace('0009-T', '0010-TR')
    server.threads.set(qnaPlacedDoc, [qnaQuestion({ id: 40, seq: 1 })])
    server.threads.set(report, [qnaQuestion({ id: 41, seq: 1 })])
    const { wrapper, frames } = await qnaMountFrame(qnaPlacedSelection())
    await qnaOpenTab(wrapper)
    const unanswered = () => qnaOrder(wrapper).filter(([, state]) => state !== 'answered').length
    expect([unanswered(), qnaTabLabels(wrapper).includes('Q&A (2)')]).toEqual([2, true])
    server.thread(report).push(qnaQuestion({ id: 42, seq: 2, asker_kind: 'human' }))
    await qnaReceive(frames, clock, 'qna_q_registered', { docId: qnaPlacedDoc, payload: { doc_id: qnaPlacedDoc } })
    expect([unanswered(), qnaTabLabels(wrapper).includes('Q&A (3)')]).toEqual([3, true])
    server.item(qnaPlacedDoc, 40).answers.push(qnaAnswer())
    await qnaReceive(frames, clock, 'qna_answer_registered', { docId: report, payload: { doc_id: report } })
    expect([unanswered(), qnaTabLabels(wrapper).includes('Q&A (2)')]).toEqual([2, true])
  })

  // An instruction and its report are separate Nodes, each with its own document.
  it('follows the selected Node’s document for the number', async () => {
    const { wrapper } = await qnaMountFrame(qnaSelection())
    expect(qnaTabLabels(wrapper)).toContain('Q&A (3)')
    await wrapper.setProps({ selection: qnaOtherSelection() })
    await settle(3)
    expect(server.reads(qnaOtherDoc)[0]!.path).toBe(`/api/v1/q/${qnaOtherDoc}`)
    expect(qnaTabLabels(wrapper)).toContain('Q&A (1)')
  })

  it('shows the tab without a number when the count read fails', async () => {
    server.failReads('read', serverError())
    const { wrapper } = await qnaMountFrame(SELECTIONS.sequence)
    expect(qnaTabLabels(wrapper)).toContain('Q&A')
  })

  it('shows an empty Q&A tab for a Node without a document, and reads nothing', async () => {
    const { wrapper } = await qnaMountFrame(SELECTIONS.sequenceNoDocument)
    expect(qnaTabLabels(wrapper)).toContain('Q&A')
    await qnaOpenTab(wrapper)
    expect(wrapper.get('[data-test="designer-inspector-tab-state"]').attributes('data-state')).toBe('empty')
    expect(server.reads()).toEqual([])
  })

  it.each(['graph', 'unassigned', 'conflict'] as const)('shows the Q&A tab for the %s Flow too, as a document feature', async (name) => {
    const { wrapper } = await qnaMountFrame(SELECTIONS[name])
    expect(qnaTabLabels(wrapper).some((label) => label.startsWith('Q&A'))).toBe(true)
  })

  it('shows no team handling, resume or mention copy', async () => {
    const { wrapper } = await qnaMountFrame(SELECTIONS.sequence)
    await qnaOpenTab(wrapper)
    const text = wrapper.text()
    for (const word of ['팀 내 처리', '재개', '멘트 복사', '위임']) expect(text).not.toContain(word)
  })

  it('registers a question on a card just placed, asks an AI for it and shows the answer', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await qnaMountFrame(qnaPlacedSelection())
    await qnaOpenTab(wrapper)
    expect(wrapper.find('[data-test="designer-inspector-tab-state"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="inspector-qna"]').text()).toBe('')
    await qnaAsk(wrapper, '이 작업의 완료 기준은?')
    expect(server.asks()).toHaveLength(1)
    expect(server.asks()[0]).toMatchObject({
      path: `/api/v1/q/${qnaPlacedDoc}/questions`,
      body: { asker_kind: 'human', questions: [{ body: '이 작업의 완료 기준은?' }] },
    })
    expect(server.aiRequests()).toEqual([])
    expect(qnaIds(wrapper)).toEqual([31])
    await qnaOpenWindow(wrapper, 31)
    await qnaRequestAi(31)
    expect(server.aiRequests()).toHaveLength(1)
    expect(server.aiRequests()[0]).toMatchObject({ path: `/api/v1/q/${qnaPlacedDoc}/items/31/answers/ai-request`, body: { provider_id: 'p1' } })
    expect(qnaAiWaiting(31).exists()).toBe(true)
    await qnaAiAnswerArrives(server, frames, clock, qnaPlacedDoc, '단위 테스트가 모두 통과하면 완료입니다.')
    expect(qnaItemEl(wrapper, 31).attributes('data-state')).toBe('answered')
    expect(qnaInWindow(31, '[data-test="qna-window-answer"] .inspector-qna-text').text()).toBe('단위 테스트가 모두 통과하면 완료입니다.')
    expect(qnaWindowText(31, 'qna-window-answer-side')).toBe('답: AI · Claude Opus 5.5')
  })
})
