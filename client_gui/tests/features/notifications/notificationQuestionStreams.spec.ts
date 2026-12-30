/** Which project event streams the bell's question rows open and when they read, with the real rows mounted and questions in two projects. */
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import NotificationQuestionsTab from '@/features/notifications/NotificationQuestionsTab.vue'
import { READ_AGAIN_FIRST_MS } from '@/features/notifications/questionReads'
import QnaWindowHost from '@/features/qna/QnaWindowHost.vue'
import { closeAllQnaWindows } from '@/features/qna/useQnaWindows'
import { eventSourceFake, type EventSourceFake } from '@testkit/browser/eventSourceFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { alphaPlace, betaPlace, serveNotifications } from '@testkit/seed/features/notifications/notificationReplies'
import { openNotifications } from '@testkit/seed/features/notifications/notificationScreen'
import { answeredQuestion, QUESTION_DOC_ID, questionItem, questionRow, serveQuestionDocument } from '@testkit/seed/features/notifications/questionReplies'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { qnaReceive, qnaWindowHas, qnaWindowText } from '@testkit/seed/features/qna/qnaWindowScreen'

const BETA_DOC_ID = 'q.m.1.0001-T'
const twoProjects = [{ ...questionRow, ...alphaPlace }, { ...questionRow, ...betaPlace, doc_id: BETA_DOC_ID }]

/** The projects of every stream opened so far (`all`) or still open, oldest first. */
const projectOf = (url: string) => new URL(url, 'http://app.test').searchParams.get('project')
const allStreams = (events: EventSourceFake) => events.connections.map((connection) => projectOf(connection.url))
const openStreams = (events: EventSourceFake) => events.connections.filter((connection) => !connection.closed).map((connection) => projectOf(connection.url))

function serveTwoProjects() {
  serveNotifications({ questions: apiFake.ok({ items: twoProjects }) })
  return serveQuestionDocument()
}

/** The question rows of both projects, with no project open, beside the window host; without `bell` the rows are gone. */
const RowsWithWindows = defineComponent({
  props: { bell: { type: Boolean, default: true } },
  setup: (props) => () => [
    props.bell ? h(NotificationQuestionsTab, { items: twoProjects as never, refreshKey: 0, openProjectId: null }) : null,
    h(QnaWindowHost),
  ],
})

/** How often a document was read: its questions, its record and its body. */
const documentReads = (docId: string) => apiFake.requests.filter((request) => request.method === 'GET'
  && ([`/api/v1/q/${docId}`, `/api/v1/documents/${docId}`].includes(request.path) || request.query.doc_id === docId)).length
const bothReads = () => [documentReads(QUESTION_DOC_ID), documentReads(BETA_DOC_ID)]
const activityReads = () => apiFake.requests.filter((request) => request.path === '/api/v1/ai-invoke/active').length

type Screen = Awaited<ReturnType<typeof openNotifications>>['wrapper']
const rowStates = (w: Screen) => w.findAll('[data-test="notification-question"]').map((row) => row.attributes('data-state'))
/** Whether the answer button of each row is locked. */
const answerLocked = (w: Screen) => w.findAll('.question-actions').map((row) => row.findAll('button')[2]!.attributes('disabled') !== undefined)

beforeEach(closeAllQnaWindows)

describe('project event streams of the question rows', () => {
  it.each([
    ['only the open project', 'p', ['p']],
    ['no project while none is open', null, []],
  ] as const)('subscribes to %s, with questions in two projects', async (_name, projectId, expected) => {
    serveTwoProjects()
    const { wrapper: w, events } = await openNotifications({ projectId }, 'ko', { realQuestionRows: true })
    await settle(2)
    expect(w.findAll('[data-test="notification-question"]').map((row) => row.attributes('data-state'))).toEqual(['waiting', 'waiting'])
    expect(allStreams(events)).toEqual(expected)
  })

  it('moves to the project that is opened next', async () => {
    serveTwoProjects()
    const { wrapper: w, events } = await openNotifications({}, 'ko', { realQuestionRows: true })
    await settle(2)
    await w.setProps({ projectId: 'q' })
    await settle(2)
    expect(openStreams(events)).toEqual(['q'])
  })

  it('keeps the title of a document of another project over the polls and shows the new one after a refresh', async () => {
    const clock = fakeClock()
    const server = serveTwoProjects()
    const { wrapper: w, events } = await openNotifications({}, 'ko', { realQuestionRows: true })
    await settle(2)
    server.title = 'Renamed document'
    await clock.advance(5000)
    await settle(3)
    expect(w.findAll('[data-test="notification-question"]')[1]!.text()).toContain('Beta Flow · Actual document title')
    await w.get('.notification-toolbar button').trigger('click')
    await settle(3)
    expect(w.findAll('[data-test="notification-question"]')[1]!.text()).toContain('Beta Flow · Renamed document')
    expect(allStreams(events)).toEqual(['p'])
  })

  it('closes the popover when the Flow of a question opens, and stays when it does not', async () => {
    serveTwoProjects()
    apiFake.on('GET /api/v1/flows/:id/archive', serverError(), apiFake.ok({ ok: true, archived: false, eligible: false }))
    const { wrapper: w } = await openNotifications({}, 'ko', { realQuestionRows: true })
    await settle(2)
    const press = async () => {
      await w.findAll('[data-test="notification-open-flow"]')[1]!.trigger('click')
      await settle(2)
    }
    await press()
    expect(w.emitted('close')).toBeUndefined()
    await press()
    expect(w.emitted('close')).toHaveLength(1)
  })

  it('leaves the events of a question window opened from a row of another project as they are', async () => {
    const events = eventSourceFake()
    serveTwoProjects()
    const { wrapper: w } = await mountApp(RowsWithWindows)
    await settle(2)
    expect(openStreams(events)).toEqual([])

    await w.findAll('[data-test="notification-question"]')[1]!.get('.question-actions button:not([data-test="notification-open-flow"])').trigger('click')
    await settle(2)
    expect(openStreams(events)).toEqual(['q'])
    await w.setProps({ bell: false })
    expect(openStreams(events)).toEqual(['q'])
    closeAllQnaWindows()
    await settle()
    expect(openStreams(events)).toEqual([])
  })

  it('ends a question in the window opened from its row after the row has left the list', async () => {
    const clock = fakeClock()
    const frames = projectEventFrames()
    const server = serveTwoProjects()
    const { wrapper: w } = await mountApp(RowsWithWindows)
    await settle(2)
    await w.findAll('[data-test="notification-question"]')[1]!.get('.question-actions button:not([data-test="notification-open-flow"])').trigger('click')
    await settle(2)
    await w.setProps({ bell: false })
    expect([qnaWindowText(42, 'qna-window-state'), qnaWindowHas(42, 'qna-window-form')]).toEqual(['미답변', true])

    server.items = [questionItem(42, 7, { ended: true })]
    await qnaReceive(frames, clock, 'graph_node_state_changed', { groupId: 'q.m.1', project: 'q' })
    expect([qnaWindowText(42, 'qna-window-state'), qnaWindowHas(42, 'qna-window-form')]).toEqual(['완료', false])
  })
})

describe('reads of the question rows while the popover stays open', () => {
  /** The popover with the rows of both projects; `list` is what the open-question list answers next, or null when it fails. */
  async function openBoth() {
    const clock = fakeClock()
    const state = { list: twoProjects as Record<string, unknown>[] | null }
    serveNotifications({ questions: () => (state.list ? apiFake.ok({ items: state.list }) : serverError()) })
    const server = serveQuestionDocument()
    const { wrapper: w, events } = await openNotifications({}, 'ko', { realQuestionRows: true })
    await settle(2)
    const poll = async (times = 1) => {
      for (let i = 0; i < times; i += 1) {
        await clock.advance(5000)
        await settle(2)
      }
    }
    return { clock, state, server, w, events, poll }
  }

  it('reads no document again over the polls and the project events, and answering stays open', async () => {
    const { w, events, poll } = await openBoth()
    const [before, activity] = [bothReads(), activityReads()]
    const lists = () => apiFake.requests.filter((request) => request.path === '/api/v1/q').length
    const listed = lists()
    await poll(12)
    events.latest().emit({ group_id: 'p.m.9', payload: {} }, { event: 'group_view_refresh' })
    await settle(2)
    expect(lists()).toBe(listed + 13)
    expect(bothReads()).toEqual(before)
    expect(activityReads()).toBe(activity)
    expect(answerLocked(w)).toEqual([false, false])
  })

  it('reads only the document that got a new question again', async () => {
    const { state, server, w, poll } = await openBoth()
    const [alpha, beta] = bothReads()
    server.items = [questionItem(42, 7), questionItem(43, 8)]
    state.list = [...twoProjects, { ...twoProjects[1], seq: 8 }]
    await poll()
    expect(rowStates(w)).toEqual(['waiting', 'waiting', 'waiting'])
    expect(documentReads(QUESTION_DOC_ID)).toBe(alpha)
    expect(documentReads(BETA_DOC_ID)).toBeGreaterThan(beta!)
    const after = bothReads()
    await poll(3)
    expect(bothReads()).toEqual(after)
  })

  it('reads every document again when the person refreshes', async () => {
    const { w } = await openBoth()
    const before = bothReads()
    await w.get('.notification-toolbar button').trigger('click')
    await settle(3)
    expect(bothReads()).toEqual(before.map((count) => 2 * count))
  })

  it('keeps the rows while the list cannot be read, then shows what was answered meanwhile once as answered', async () => {
    const { state, server, w, poll } = await openBoth()
    await w.get('#notification-tab-questions').trigger('click')
    const before = bothReads()
    state.list = null
    await poll(2)
    expect(w.find('[role="alert"]').exists()).toBe(true)
    expect(w.get('#notification-tab-questions').text()).toBe('질의응답')
    expect(rowStates(w)).toEqual(['waiting', 'waiting'])
    expect(answerLocked(w)).toEqual([false, false])
    expect(bothReads()).toEqual(before)

    server.items = [answeredQuestion(42, 7)]
    state.list = [twoProjects[0]!]
    await poll()
    expect(w.find('[role="alert"]').exists()).toBe(false)
    expect(rowStates(w)).toEqual(['waiting', 'done'])
    expect(documentReads(QUESTION_DOC_ID)).toBe(before[0])
    await poll()
    expect(rowStates(w)).toEqual(['waiting'])
  })

  it('reads the AI activity of a Flow once for all of its rows while a run locks them, and unlocks them when it ends', async () => {
    const clock = fakeClock()
    eventSourceFake()
    serveQuestionDocument()
    let active = true
    apiFake.on('GET /api/v1/ai-invoke/active', () => apiFake.ok({ active }))
    const items = [twoProjects[1], { ...twoProjects[1], doc_id: 'q.m.1.0002-T' }]
    const { wrapper: w } = await mountApp(NotificationQuestionsTab, { props: { items: items as never, refreshKey: 0, openProjectId: 'p' } })
    await settle(2)
    expect(answerLocked(w)).toEqual([true, true])
    const before = activityReads()
    await clock.advance(READ_AGAIN_FIRST_MS)
    await settle(2)
    expect(activityReads()).toBe(before + 1)
    expect(answerLocked(w)).toEqual([true, true])

    active = false
    await clock.advance(2 * READ_AGAIN_FIRST_MS)
    await settle(2)
    expect(activityReads()).toBe(before + 2)
    expect(answerLocked(w)).toEqual([false, false])
    await clock.advance(20 * READ_AGAIN_FIRST_MS)
    expect(activityReads()).toBe(before + 2)
  })

  it('reads nothing after the popover is closed', async () => {
    const { clock, w } = await openBoth()
    apiFake.on('GET /api/v1/documents/content', serverError())
    await w.get('.notification-toolbar button').trigger('click')
    await settle(3)
    w.unmount()
    const before = apiFake.requests.length
    await clock.advance(20 * READ_AGAIN_FIRST_MS)
    expect(apiFake.requests).toHaveLength(before)
  })
})
