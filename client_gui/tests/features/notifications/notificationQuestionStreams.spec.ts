/** Which project event streams the bell's question rows open, with the real rows mounted and questions in two projects. */
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import NotificationQuestionsTab from '@/features/notifications/NotificationQuestionsTab.vue'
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
import { questionItem, questionRow, serveQuestionDocument } from '@testkit/seed/features/notifications/questionReplies'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { qnaReceive, qnaWindowHas, qnaWindowText } from '@testkit/seed/features/qna/qnaWindowScreen'

const twoProjects = [{ ...questionRow, ...alphaPlace }, { ...questionRow, ...betaPlace, doc_id: 'q.m.1.0001-T' }]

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

  it('shows a change of another project with the next poll', async () => {
    const clock = fakeClock()
    const server = serveTwoProjects()
    const { wrapper: w, events } = await openNotifications({}, 'ko', { realQuestionRows: true })
    await settle(2)
    server.title = 'Renamed document'
    await clock.advance(5000)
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
