import { beforeEach, describe, expect, it } from 'vitest'
import NotificationQuestionsTab from '@/features/notifications/NotificationQuestionsTab.vue'
import { closeAllQnaWindows, qnaWindowDocuments } from '@/features/qna/useQnaWindows'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { alphaPlace, betaPlace } from '@testkit/seed/features/notifications/notificationReplies'
import { questionItem, questionRow, serveQuestionDocument } from '@testkit/seed/features/notifications/questionReplies'

/** The first action after [Open Flow]. */
const OPEN_QUESTION = 'button:not([data-test="notification-open-flow"])'

beforeEach(() => {
  eventSourceFake()
  closeAllQnaWindows()
})

describe('question notification list', () => {
  it('names one document for several of its questions, including an untitled one, and follows a rename', async () => {
    const server = serveQuestionDocument({ items: [questionItem(42, 7), questionItem(43, 8, { title: 'Second question' })] })
    const { wrapper: w } = await mountApp(NotificationQuestionsTab, {
      props: { items: [{ ...questionRow, ...alphaPlace }, { ...questionRow, ...alphaPlace, seq: 8, title: '' }], refreshKey: 0, openProjectId: 'p' },
    })
    await settle(2)

    expect(w.findAll('[data-test="notification-question"]')).toHaveLength(2)
    expect(w.text().match(/First Flow · Actual document title/g)).toHaveLength(2)
    expect(w.text()).not.toContain(questionRow.title)

    for (const action of w.findAll('.question-actions').map((row) => row.get(OPEN_QUESTION))) await action.trigger('click')
    const [opened] = qnaWindowDocuments.value
    expect(opened!.windows.map((win) => win.itemId)).toEqual([42, 43])
    expect(opened!.target).toMatchObject({
      title: 'Actual document title',
      cardDocuments: [expect.objectContaining({ title: 'Actual document title' })],
    })

    server.title = 'Renamed document'
    await w.setProps({ refreshKey: 1 })
    await settle(2)
    expect(w.text().match(/First Flow · Renamed document/g)).toHaveLength(2)
  })

  it('names and answers each question in its own project', async () => {
    serveQuestionDocument()
    const { wrapper: w } = await mountApp(NotificationQuestionsTab, {
      props: { items: [{ ...questionRow, ...alphaPlace }, { ...questionRow, ...betaPlace, doc_id: 'q.m.1.0001-T' }], refreshKey: 0, openProjectId: 'p' },
    })
    await settle(2)

    expect(w.findAll('[data-test="notification-project"]').map((name) => name.text())).toEqual(['Alpha', 'Beta'])
    await w.findAll('[data-test="notification-question"]')[1]!.get(`.question-actions ${OPEN_QUESTION}`).trigger('click')
    expect(qnaWindowDocuments.value.map((opened) => opened.target.projectId)).toEqual(['q'])
  })
})
