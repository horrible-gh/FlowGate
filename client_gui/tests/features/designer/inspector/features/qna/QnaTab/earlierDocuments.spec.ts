import { beforeEach, describe, expect, it } from 'vitest'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { qnaIds, qnaItemEl, qnaMountTab, qnaOpenWindow, qnaOrder } from '@testkit/seed/features/designer/inspector/features/qna/qnaTabScreen'
import { qnaAnswer, qnaQuestion, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaCardLine, qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaModeBadge, qnaWindowHas, qnaWindowOf, qnaWindowText } from '@testkit/seed/features/qna/qnaWindowScreen'
import { settle } from '@testkit/time/settle'

const FIRST = 'flowgate.v02.0048.0001-R'
const SECOND = 'flowgate.v02.0048.0002-B'
const PRESENT = 'flowgate.v02.0048.0003-R'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
  server.threads.set(FIRST, [
    qnaQuestion({ id: 50, seq: 1, title: 'asked on the first', answers: [qnaAnswer({ body: 'answered on the first' })] }),
    qnaQuestion({ id: 51, seq: 2, title: 'left without an answer' }),
  ])
  server.threads.set(SECOND, [qnaQuestion({ id: 60, seq: 1, title: 'asked on the second', answers: [qnaAnswer()] })])
  server.threads.set(PRESENT, [qnaQuestion({ id: 70, seq: 1, title: 'asked on the present one' })])
  server.predecessors.set(PRESENT, [SECOND, FIRST])
  apiFake.on('GET /api/v1/documents/content', () => apiFake.ok({ content: 'body' }))
})

/** The start card of a Flow on its present document. */
const startCard = (docId = PRESENT): InspectorTarget =>
  qnaTarget({ docId, cardDocuments: [qnaCardLine(docId, { slot: 'requirement', docType: docId.split('-').pop()! })] })

describe('the questions of a start card whose kind was changed', () => {
  it('lists the questions of every earlier document once, as done ones after the open question of the present one', async () => {
    const { wrapper } = await qnaMountTab(startCard())
    expect(qnaOrder(wrapper)).toEqual([[70, 'waiting'], [60, 'answered'], [50, 'answered'], [51, 'answered']])
    expect(wrapper.get('[data-test="qna-done-count"]').text()).toBe('3')
  })

  it('opens a question of an earlier document read only, with its answer', async () => {
    const { wrapper } = await qnaMountTab(startCard())
    await qnaOpenWindow(wrapper, 50)
    expect(qnaWindowOf(50)!.querySelector('[data-test="qna-window-answer"]')!.textContent).toContain('answered on the first')
    expect(qnaWindowText(50, 'qna-window-doc')).toBe(`문서: ${FIRST}`)
    expect(qnaModeBadge()?.textContent).toBe('읽기 전용')
  })

  it('offers no answer on a question left open on an earlier document', async () => {
    const { wrapper } = await qnaMountTab(startCard())
    await qnaOpenWindow(wrapper, 51)
    expect(qnaWindowHas(51, 'qna-window-form')).toBe(false)
    expect(server.writes()).toEqual([])
  })

  it('shows the present questions while the earlier ones are not read, and beside the error of a failed read until the retry', async () => {
    server.predecessors.clear()
    const { wrapper } = await qnaMountTab(startCard())
    expect(qnaIds(wrapper)).toEqual([70])

    server.predecessors.set(SECOND, [FIRST])
    server.threads.set(SECOND, [])
    await wrapper.setProps({ target: startCard(SECOND) })
    server.failReads('read', serverError())
    await settle(3)
    expect(wrapper.get('[data-test="inspector-pane-state"]').attributes('data-state')).toBe('error')
    server.failReads('read', null)
    await wrapper.get('[data-test="inspector-pane-retry"]').trigger('click')
    await settle(3)
    expect(qnaIds(wrapper)).toEqual([50, 51])
    expect(qnaItemEl(wrapper, 70).exists()).toBe(false)
  })

  it('reads no other document for a start card whose kind never changed', async () => {
    server.predecessors.clear()
    const { wrapper } = await qnaMountTab(startCard())
    expect(qnaIds(wrapper)).toEqual([70])
    expect(server.reads(FIRST)).toEqual([])
  })
})
