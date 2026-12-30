import { beforeEach, describe, expect, it } from 'vitest'
import { qnaDoc, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaEmptyTarget, qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaWindowHas, qnaWindowOf, qnaWindowText } from '@testkit/seed/features/qna/qnaWindowScreen'
import { qnaMountTab, qnaIds, qnaItemEl, qnaOpenWindow, qnaOrder } from '@testkit/seed/features/designer/inspector/features/qna/qnaTabScreen'
import { settle } from '@testkit/time/settle'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

describe('the questions of the target document', () => {
  it('reads the target document once and shows waiting first, then open, then answered', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    expect(server.reads()).toHaveLength(1)
    expect(server.reads()[0]!.path).toBe(`/api/v1/q/${qnaDoc}`)
    expect(qnaOrder(wrapper)).toEqual([
      [10, 'waiting'],
      [13, 'waiting'],
      [12, 'open'],
      [11, 'answered'],
    ])
    // The response proves only answered or not: every unanswered question is Unanswered (neutral) whoever asked it, and the asker kind is never shown as a team review or a hand-off.
    for (const id of [10, 13, 12]) {
      expect(qnaItemEl(wrapper, id).find('[data-test="qna-item-state"]').text(), String(id)).toBe('미답변')
      expect(qnaItemEl(wrapper, id).find('[data-test="qna-item-state"]').attributes('data-tone'), String(id)).toBe('neutral')
    }
    expect(wrapper.text()).not.toContain('팀 내 검토')
    expect(qnaItemEl(wrapper, 11).find('[data-test="qna-item-state"]').text()).toBe('완료')
    // The answered question folds under the done group while questions are pending.
    expect(wrapper.find('[data-test="qna-done-group"]').attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-test="qna-done-count"]').text()).toBe('1')
    expect(qnaItemEl(wrapper, 11).attributes('style')).toContain('display: none')
    await wrapper.find('[data-test="qna-done-group"]').trigger('click')
    expect(qnaItemEl(wrapper, 11).attributes('style') ?? '').not.toContain('display: none')
  })

  it('opens the done group for a document whose questions are all answered', async () => {
    server.threads.set(qnaDoc, [server.item(qnaDoc, 11)])
    const { wrapper } = await qnaMountTab(qnaTarget())
    expect(wrapper.find('[data-test="qna-done-group"]').attributes('aria-expanded')).toBe('true')
    expect(qnaItemEl(wrapper, 11).attributes('style') ?? '').not.toContain('display: none')
  })

  it('puts a question that ended without an answer in the done group as Complete, its window without a form', async () => {
    server.item(qnaDoc, 10).ended = true
    const { wrapper } = await qnaMountTab(qnaTarget())
    expect(qnaOrder(wrapper)).toEqual([[13, 'waiting'], [12, 'open'], [10, 'answered'], [11, 'answered']])
    expect(qnaItemEl(wrapper, 10).find('[data-test="qna-item-state"]').text()).toBe('완료')
    expect(wrapper.find('[data-test="qna-done-count"]').text()).toBe('2')
    await qnaOpenWindow(wrapper, 10)
    expect(qnaWindowHas(10, 'qna-window-form')).toBe(false)
  })

  it('reads the questions of the card’s document again when the card gets a new attempt, not for another change of its run', async () => {
    const run = (attemptId: string, status = 'open') =>
      qnaTarget({ nodeRun: { status, openedAt: null, finishedAt: null, resultDocId: null, attemptId } })
    const { wrapper } = await qnaMountTab(run('att_1'))
    await wrapper.setProps({ target: run('att_1', 'review') })
    await settle(3)
    expect(server.reads()).toHaveLength(1)
    server.item(qnaDoc, 13).ended = true
    await wrapper.setProps({ target: run('att_2') })
    await settle(3)
    expect(server.reads()).toHaveLength(2)
    expect(qnaItemEl(wrapper, 13).attributes('data-state')).toBe('answered')
  })

  // Who answered is read in the window; the list line keeps who asked only.
  it('shows who asked and who answered, never a guessed provider', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    expect(qnaItemEl(wrapper, 11).find('[data-test="qna-answer"]').exists()).toBe(false)
    await qnaOpenWindow(wrapper, 11)
    expect(qnaWindowText(11, 'qna-window-answer-side')).toBe('답: 사람')
    expect(qnaItemEl(wrapper, 10).find('[data-test="qna-item-asker"]').text()).toBe('AI · Claude Opus 5.5')
    expect(qnaItemEl(wrapper, 13).find('[data-test="qna-item-asker"]').text()).toBe('AI(실행 정보 없음 — 외부/미확인)')
    expect(qnaItemEl(wrapper, 12).find('[data-test="qna-item-asker"]').text()).toBe('사람')
    expect(qnaWindowOf(11)!.querySelector('[data-test="qna-window-answer"] .inspector-qna-text')?.textContent).toBe('ok')
  })

  // The list is for looking over and opening; the form is the window's.
  it('keeps options, answer field, send and AI line out of the list, and gives an unanswered question’s window the form and an answered one’s none', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    for (const id of [10, 11, 12, 13]) {
      for (const test of ['qna-answer-form', 'qna-option', 'qna-answer-body-input', 'qna-answer-submit', 'qna-ai', 'qna-ai-request', 'qna-answer']) {
        expect(qnaItemEl(wrapper, id).find(`[data-test="${test}"]`).exists(), `${id} ${test}`).toBe(false)
      }
      expect(qnaItemEl(wrapper, id).find('[data-test="qna-open"]').exists(), String(id)).toBe(true)
    }
    for (const id of [10, 12, 13]) {
      await qnaOpenWindow(wrapper, id)
      expect(qnaWindowHas(id, 'qna-window-form'), String(id)).toBe(true)
    }
    expect([...qnaWindowOf(10)!.querySelectorAll('[data-test="qna-window-option"]')].map((el) => el.textContent)).toEqual(['코드 품질', '성능'])
    expect(qnaWindowOf(13)!.querySelectorAll('[data-test="qna-window-option"]')).toHaveLength(0)
    await qnaOpenWindow(wrapper, 11)
    expect(qnaWindowHas(11, 'qna-window-form')).toBe(false)
    expect(server.writes()).toEqual([])
  })

  // The button that opens a question's window is the same document icon as the document lines, not an outside-link arrow.
  it('opens a question with the document icon whose tooltip says open', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    const button = qnaItemEl(wrapper, 10).get('[data-test="qna-open"]')
    expect([button.attributes('data-icon'), button.attributes('title'), button.attributes('aria-label'), button.text()]).toEqual(['document', '열기', '열기', ''])
    expect(wrapper.text()).not.toContain('↗')
  })

  it('shows only the question line, with no empty sentence, for a document without questions', async () => {
    const { wrapper } = await qnaMountTab(qnaEmptyTarget())
    expect(wrapper.find('[data-test="qna-ask"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="inspector-pane-state"]').exists()).toBe(false)
    expect(qnaIds(wrapper)).toEqual([])
    expect(wrapper.text()).toBe('')
  })
})
