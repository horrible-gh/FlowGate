import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import { receiveFlowOpens, type FlowOpenRequest } from '@/core/overlay/flowOpenPort'
import NotificationQuestionDocument from '@/features/notifications/NotificationQuestionDocument.vue'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { closeAllQnaWindows, qnaWindowDocuments } from '@/features/qna/useQnaWindows'
import { eventSourceFake, type EventSourceFake } from '@testkit/browser/eventSourceFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, serverError } from '@testkit/network/httpErrors'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  answeredQuestion,
  QUESTION_DOC_ID,
  questionRow,
  questionTarget,
  serveQuestionDocument,
} from '@testkit/seed/features/notifications/questionReplies'

const AI_REQUEST = `POST /api/v1/q/${encodeURIComponent(QUESTION_DOC_ID)}/items/42/answers/ai-request`

async function openRow(locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<{ wrapper: VueWrapper; events: EventSourceFake }> {
  const events = eventSourceFake()
  const { wrapper } = await mountApp(NotificationQuestionDocument, {
    props: { target: questionTarget, rows: [questionRow], flowName: 'Flow Alpha', projectName: 'Alpha', refreshKey: 0, openProjectId: 'p' },
    locale,
  })
  await settle(2)
  return { wrapper, events }
}

const OPEN_FLOW = '[data-test="notification-open-flow"]'
const OPEN_FLOW_FAILURE = '[data-test="notification-open-flow-failure"]'
const ARCHIVE = 'GET /api/v1/flows/:id/archive'
/** The actions after [Open Flow]: open, answer, AI answer. */
const actions = (w: VueWrapper) => w.findAll(`.question-actions button:not(${OPEN_FLOW})`)

/** What the Designer is asked to open. */
function flowOpens(): FlowOpenRequest[] {
  const opened: FlowOpenRequest[] = []
  onTestFinished(receiveFlowOpens((request) => { opened.push(request) }))
  return opened
}

beforeEach(closeAllQnaWindows)

describe('question notification row', () => {
  it.each(['ko', 'en', 'ja'] as const)('shows the saved question, its affiliation and three accessible icons in %s', async (locale) => {
    serveQuestionDocument()
    const { wrapper: w } = await openRow(locale)
    expect(w.text()).toContain('Q7 Stored question body')
    expect(w.text()).toContain('Flow Alpha · Actual document title')
    expect(w.get('.notification-meta').text()).toMatch(/^Alpha · /)
    expect(w.text()).not.toContain(questionRow.title)
    const buttons = actions(w)
    expect(buttons).toHaveLength(3)
    for (const button of buttons) expect(button.attributes('aria-label')).toBe(button.attributes('title'))

    await buttons[0]!.trigger('click')
    expect(qnaWindowDocuments.value).toHaveLength(1)
    const [opened] = qnaWindowDocuments.value
    expect(opened!.windows.map((win) => win.itemId)).toEqual([42])
    expect(opened!.target).toMatchObject({
      ...questionTarget,
      title: 'Actual document title',
      cardDocuments: [expect.objectContaining({ docId: QUESTION_DOC_ID, title: 'Actual document title', hasBody: true })],
    })

    // The answer window is drawn by the Frame; a stand-in textarea shows the row moves the focus into it.
    const textarea = document.createElement('textarea')
    const form = document.createElement('div')
    form.dataset.test = 'qna-window'
    form.dataset.item = '42'
    form.append(textarea)
    document.body.append(form)
    await buttons[1]!.trigger('click')
    expect(document.activeElement).toBe(textarea)
    form.remove()

    await buttons[2]!.trigger('click')
    await w.get('.question-ai button').trigger('click')
    await settle()
    const sent = apiFake.requests.filter((request) => `${request.method} ${request.path}` === AI_REQUEST)
    expect(sent.map((request) => request.body)).toEqual([{ provider_id: 'ai' }])
  })

  it('uses the document id while the document is unreadable, never a question title', async () => {
    serveQuestionDocument({ documentFails: true })
    const { wrapper: w } = await openRow()
    expect(w.text()).toContain(QUESTION_DOC_ID)
    expect(w.text()).not.toContain(questionRow.title)
    await actions(w)[0]!.trigger('click')
    expect(qnaWindowDocuments.value[0]!.target).toMatchObject({ title: QUESTION_DOC_ID })
  })

  it('offers no AI request without a provider and blocks the actions of a disposed Flow', async () => {
    const server = serveQuestionDocument({ providers: [], defaultProviderId: null })
    const { wrapper: w } = await openRow()
    await actions(w)[2]!.trigger('click')
    expect(w.get('.question-ai button').attributes('disabled')).toBeDefined()
    expect(apiFake.requests.filter((request) => request.method === 'POST')).toEqual([])

    server.groupDisposed = true
    await w.setProps({ refreshKey: 1 })
    await settle(2)
    expect(actions(w)[1]!.attributes('disabled')).toBeDefined()
    expect(actions(w)[2]!.attributes('disabled')).toBeDefined()
  })

  it('shows the AI answering, then answered once the server registers the answer', async () => {
    const clock = fakeClock()
    const server = serveQuestionDocument()
    const { wrapper: w, events } = await openRow()
    await actions(w)[2]!.trigger('click')
    await w.get('.question-ai button').trigger('click')
    await settle(2)
    expect(w.text()).toContain('AI 답변 중')

    server.items = [answeredQuestion(42, 7)]
    events.latest().emit({ group_id: 'p.m.1', doc_id: QUESTION_DOC_ID, payload: {} }, { event: 'qna_answer_registered' })
    // The questions are read again once the burst of events has been coalesced.
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(2)
    expect(w.text()).toContain('답변 완료')
  })

  it.each([['ko', '플로우 열기'], ['en', 'Open Flow'], ['ja', 'フローを開く']] as const)('puts the open Flow button first in %s', async (locale, name) => {
    serveQuestionDocument()
    const { wrapper: w } = await openRow(locale)
    const first = w.get('.question-actions button')
    expect(first.attributes('data-test')).toBe('notification-open-flow')
    expect([first.attributes('title'), first.attributes('aria-label')]).toEqual([name, name])
  })

  it('opens the Flow of the question once for repeated presses, and opens no question window', async () => {
    serveQuestionDocument()
    const opened = flowOpens()
    const hold = apiFake.hold()
    const check = apiFake.on(ARCHIVE, hold.reply)
    const { wrapper: w } = await openRow()
    const button = w.get(OPEN_FLOW).element as HTMLButtonElement
    button.click()
    button.click()
    await settle(2)
    expect(button.disabled).toBe(true)
    button.click()
    expect(opened).toEqual([])
    hold.release(apiFake.ok({ ok: true, archived: false, eligible: false }))
    await settle(2)
    expect(check.requests).toHaveLength(1)
    expect(opened).toEqual([{ projectId: 'p', flowId: 'p.m.1', flowName: 'Flow Alpha' }])
    expect(w.emitted('flow-opened')).toHaveLength(1)
    expect(qnaWindowDocuments.value).toEqual([])
  })

  it.each([
    ['deleted', httpError(404, { ok: false, error: { code: 'flow_not_found', message: 'm' } }), '삭제된 플로우라 열 수 없습니다.'],
    ['not permitted', httpError(403, { ok: false, error: { code: 'flow_access_denied', message: 'm' } }), '이 플로우를 볼 권한이 없어 열 수 없습니다.'],
    ['not answered for', serverError(), '플로우를 열지 못했습니다. 다시 시도해 주세요.'],
  ])('says on the row why a Flow that is %s does not open, and opens it on a later press', async (_name, reply, text) => {
    serveQuestionDocument()
    const opened = flowOpens()
    apiFake.on(ARCHIVE, reply, apiFake.ok({ ok: true, archived: false, eligible: false }))
    const { wrapper: w } = await openRow()
    await w.get(OPEN_FLOW).trigger('click')
    await settle(2)
    expect(w.get(OPEN_FLOW_FAILURE).text()).toBe(text)
    expect(opened).toEqual([])
    expect(w.emitted('flow-opened')).toBeUndefined()

    await w.get(OPEN_FLOW).trigger('click')
    await settle(2)
    expect(w.find(OPEN_FLOW_FAILURE).exists()).toBe(false)
    expect(opened).toHaveLength(1)
  })

  it('shows a failed read with a retry that reads the questions again', async () => {
    serveQuestionDocument()
    apiFake.on('GET /api/v1/q/:doc', serverError(), apiFake.ok({ qa: { doc_id: QUESTION_DOC_ID, status: 'pending', items: [] } }))
    const { wrapper: w } = await openRow()
    expect(w.get('[role="alert"]').exists()).toBe(true)
    expect(w.find('[data-test="notification-question"]').attributes('data-state')).toBe('loading')

    await w.get('.question-retry').trigger('click')
    await settle(2)
    expect(apiFake.requests.filter((request) => request.path === `/api/v1/q/${encodeURIComponent(QUESTION_DOC_ID)}`)).toHaveLength(2)
  })
})
