import { beforeEach, describe, expect, it } from 'vitest'
import { qnaWindowDocuments } from '@/features/qna/useQnaWindows'
import { INSPECTOR_HOST } from '@/features/designer/inspector/inspectorHost'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import QnaTab from '@/features/designer/inspector/features/qna/QnaTab.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { notFound, serverError } from '@testkit/network/httpErrors'
import { qnaIds, qnaItemEl, qnaMountTab, qnaOpenWindow, qnaOrder } from '@testkit/seed/features/designer/inspector/features/qna/qnaTabScreen'
import { QnaTabWithWindows } from '@testkit/seed/features/designer/inspector/features/qna/qnaWindowsHost'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { qnaAnswer, qnaDoc, qnaEmptyDoc, qnaFlow, qnaOtherDoc, qnaQuestion, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaCardLine, qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaReceive, qnaSend, qnaWindowHas, qnaWindowText, qnaWrite } from '@testkit/seed/features/qna/qnaWindowScreen'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const ROOT_DOC = 'flowgate.v02.0048.0001-R'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
  server.threads.set(ROOT_DOC, [
    qnaQuestion({ id: 50, seq: 1, title: 'asked by another card' }),
    qnaQuestion({ id: 51, seq: 2, title: 'asked by this card' }),
    qnaQuestion({ id: 52, seq: 3, title: 'answered', answers: [qnaAnswer()] }),
  ])
})

const NODE_RUN = { status: 'open', openedAt: null, finishedAt: null, resultDocId: null }
const asked = (...itemIds: number[]) => itemIds.map((itemId) => ({ itemId, docId: ROOT_DOC, docType: 'R' }))
const INSTRUCTION_LINE = qnaCardLine(qnaEmptyDoc, { slot: 'instruction', docType: 'T' })

/** A card standing on its instruction, which has no question, with a report that has one. */
const cardTarget = (fields: Partial<InspectorTarget> = {}): InspectorTarget =>
  qnaTarget({ docId: qnaEmptyDoc, cardDocuments: [INSTRUCTION_LINE, qnaCardLine(qnaOtherDoc)], ...fields })
const raisingTarget = (): InspectorTarget => cardTarget({ nodeRun: { ...NODE_RUN, raisedQuestions: asked(51, 52) } })
const oneLine = () => qnaTarget({ cardDocuments: [qnaCardLine(qnaDoc)] })
const twoLines = () => qnaTarget({ cardDocuments: [qnaCardLine(qnaDoc), qnaCardLine(qnaOtherDoc)] })
const docNames = (wrapper: Parameters<typeof qnaIds>[0]) => wrapper.findAll('[data-test="qna-item-doc"]').map((el) => [el.text(), el.attributes('title')])

describe('the questions of a card with several documents', () => {
  it('lists the report’s question while the card stands on its instruction: the report goes unnamed, the instruction is named', async () => {
    server.threads.set(qnaEmptyDoc, [qnaQuestion({ id: 60, seq: 1 })])
    const { wrapper } = await qnaMountTab(cardTarget())
    expect(qnaOrder(wrapper)).toEqual([[60, 'waiting'], [20, 'waiting']])
    expect(docNames(wrapper)).toEqual([['지시서', qnaEmptyDoc]])
    expect(qnaItemEl(wrapper, 20).text()).not.toContain('레포트')
  })

  it('adds only the questions its own AI asked on another card’s document, the answered one in the done group', async () => {
    const { wrapper } = await qnaMountTab(raisingTarget())
    expect(qnaOrder(wrapper)).toEqual([[20, 'waiting'], [51, 'waiting'], [52, 'answered']])
    expect(docNames(wrapper).map(([name]) => name)).toEqual(['요구사항', '요구사항'])
    expect(wrapper.find('[data-test="qna-done-count"]').text()).toBe('1')
  })

  it('moves the unanswered questions of the attempt before to the done group once the card is started again, in their open windows too', async () => {
    apiFake.on('GET /api/v1/documents/content', () => apiFake.ok({ content: 'body' }))
    const clock = fakeClock()
    const attempt = (attemptId: string, fields: Partial<InspectorTarget> = {}, ...raised: ReturnType<typeof asked>) =>
      cardTarget({ nodeRun: { ...NODE_RUN, attemptId, raisedQuestions: [...asked(51, 52), ...raised] }, ...fields })
    const { wrapper, frames } = await qnaMountTab(attempt('att_1'))
    expect(qnaOrder(wrapper)).toEqual([[20, 'waiting'], [51, 'waiting'], [52, 'answered']])
    await qnaOpenWindow(wrapper, 20)
    await qnaOpenWindow(wrapper, 51)
    const windows = () => [20, 51].map((id) => [qnaWindowText(id, 'qna-window-state'), qnaWindowHas(id, 'qna-window-form')])
    expect(windows()).toEqual([['미답변', true], ['미답변', true]])

    // The report left the card with its attempt; the other question is on another card's document.
    server.item(ROOT_DOC, 51).ended = true
    server.item(qnaOtherDoc, 20).ended = true
    await qnaReceive(frames, clock, 'graph_node_state_changed', { groupId: qnaFlow })
    await wrapper.setProps({ target: attempt('att_2', { cardDocuments: [INSTRUCTION_LINE] }, { itemId: 20, docId: qnaOtherDoc, docType: 'TR' }) })
    await settle(3)
    expect(qnaOrder(wrapper).map(([, state]) => state)).toEqual(['answered', 'answered', 'answered'])
    expect(wrapper.find('[data-test="qna-done-count"]').text()).toBe('3')
    expect(windows()).toEqual([['완료', false], ['완료', false]])
  })

  it('waits for the first read of every document before it shows the list', async () => {
    const { wrapper } = await qnaMountTab(oneLine())
    const release = server.holdNext('read')
    await wrapper.setProps({ target: twoLines() })
    await settle(3)
    expect(qnaIds(wrapper)).toEqual([])
    expect(wrapper.get('[data-test="inspector-qna"]').attributes('data-status')).toBe('loading')
    release()
    await settle(3)
    expect(qnaIds(wrapper)).toEqual([10, 13, 20, 12, 11])
  })

  it('keeps the questions it could read beside the error of a document it could not, and the retry reads it again', async () => {
    const { wrapper } = await qnaMountTab(oneLine())
    server.refuseNext('read', serverError())
    await wrapper.setProps({ target: twoLines() })
    await settle(3)
    expect(qnaIds(wrapper)).toEqual([10, 13, 12, 11])
    expect(wrapper.get('[data-test="inspector-pane-state"]').attributes('data-state')).toBe('error')
    await wrapper.get('[data-test="inspector-pane-retry"]').trigger('click')
    await settle(3)
    expect(qnaIds(wrapper)).toEqual([10, 13, 20, 12, 11])
    expect(wrapper.find('[data-test="inspector-pane-state"]').exists()).toBe(false)
  })

  it('reads again when a question of the card’s other document changes', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await qnaMountTab(cardTarget())
    server.thread(qnaOtherDoc).push(qnaQuestion({ id: 21, seq: 2 }))
    await qnaReceive(frames, clock, 'qna_q_registered', { docId: qnaOtherDoc, payload: { doc_id: qnaOtherDoc } })
    expect(qnaIds(wrapper)).toEqual([20, 21])
  })

  it('shows the one document only, without its name, when read as history', async () => {
    installInspectorFeatureMessages()
    projectEventFrames()
    const { wrapper } = await mountApp(QnaTab, { props: { target: twoLines(), history: true } })
    await settle(3)
    expect(qnaIds(wrapper)).toEqual([10, 13, 12, 11])
    expect(docNames(wrapper)).toEqual([])
    expect(server.reads(qnaOtherDoc)).toEqual([])
  })
})

describe('the window of a question on another document of the card', () => {
  it('answers on the question’s own document', async () => {
    const { wrapper } = await qnaMountTab(cardTarget())
    await qnaOpenWindow(wrapper, 20)
    expect(qnaWindowText(20, 'qna-window-doc')).toBe(`문서: ${qnaOtherDoc}`)
    await qnaWrite(20, 'yes')
    await qnaSend(20)
    expect(server.answers().map((request) => request.path)).toEqual([`/api/v1/q/${qnaOtherDoc}/items/20/answers`])
  })

  it.each([
    ['offers the answer form once the body of another card’s document was read', () => apiFake.ok({ content: 'body' }), true],
    ['offers the answer form on a blank document too', () => apiFake.ok({ content: '  ' }), true],
    ['keeps the form closed while that document has no file', () => notFound(), false],
  ])('%s', async (_label, content, form) => {
    apiFake.on('GET /api/v1/documents/content', content)
    const { wrapper } = await qnaMountTab(raisingTarget())
    await qnaOpenWindow(wrapper, 51)
    expect(qnaWindowText(51, 'qna-window-doc')).toBe(`문서: ${ROOT_DOC}`)
    expect(qnaWindowHas(51, 'qna-window-form')).toBe(form)
    expect(qnaWindowHas(51, 'qna-window-blocked')).toBe(!form)
  })

  it('takes the card lines the selected card is read again with', async () => {
    const { wrapper } = await qnaMountTab(cardTarget({ cardDocuments: [INSTRUCTION_LINE, qnaCardLine(qnaOtherDoc, { hasBody: false })] }))
    await qnaOpenWindow(wrapper, 20)
    expect(qnaWindowHas(20, 'qna-window-form')).toBe(false)
    await wrapper.setProps({ target: cardTarget() })
    await settle(3)
    expect(qnaWindowHas(20, 'qna-window-form')).toBe(true)
    expect(qnaWindowDocuments.value.map((entry) => entry.target.docId)).toEqual([qnaOtherDoc])
  })

  it('sends no answer when the Flow’s archive check refuses it', async () => {
    installInspectorFeatureMessages()
    projectEventFrames()
    const { wrapper } = await mountApp(QnaTabWithWindows, {
      props: { target: cardTarget() },
      provide: { [INSPECTOR_HOST as symbol]: { request: () => undefined, flowWritable: () => false } },
    })
    await settle(3)
    await qnaOpenWindow(wrapper, 20)
    await qnaWrite(20, 'yes')
    await qnaSend(20)
    expect(server.answers()).toEqual([])
    expect(qnaItemEl(wrapper, 20).attributes('data-state')).toBe('waiting')
  })
})
