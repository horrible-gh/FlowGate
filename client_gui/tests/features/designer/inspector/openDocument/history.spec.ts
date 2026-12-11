import { describe, expect, it, onTestFinished } from 'vitest'
import QnaTab from '@/features/designer/inspector/features/qna/QnaTab.vue'
import { openDocument } from '@/features/designer/inspector/openDocument'
import { closeAllDocumentWindows, documentWindowList } from '@/features/documentWindow'
import { closeAllQnaWindows } from '@/features/qna/useQnaWindows'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { QnaTabWithWindows } from '@testkit/seed/features/designer/inspector/features/qna/qnaWindowsHost'
import { targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  FLOW,
  ROOT_R,
  kindSwitchServer,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import { bOn } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { settle } from '@testkit/time/settle'

const UNASSIGNED = { ownership: 'unassigned', viewMode: 'draft' } as const

/** The questions of the old document: one asked by the AI with an option, one asked by a person and answered. */
const thread = (docId: string) => ({
  qa: {
    doc_id: docId,
    status: 'pending',
    items: [
      { id: 11, seq: 1, title: '기능 범위', body: '범위가 어디까지입니까?', asker_kind: 'ai', options: [{ id: 'a', label: '전체' }], answers: [] },
      { id: 12, seq: 2, title: '우선순위', body: '먼저 할 것은?', asker_kind: 'human', answer_count: 1, answers: [{ id: 1, body: '로그인', author_kind: 'human', author_name: '홍길동' }] },
    ],
  },
})

const inBody = (selector: string) => document.body.querySelector(selector)

/** The Q&A tab of the old document (the target it was opened for, with the old id). */
async function mountHistory() {
  const server = kindSwitchServer({ quietReads: true })
  server.qa = thread
  onTestFinished(closeAllQnaWindows)
  const target = { ...targetOf(bOn(UNASSIGNED)), docId: ROOT_R }
  const { wrapper } = await mountApp(QnaTab, { props: { target, history: true } })
  await settle(2)
  return wrapper
}

describe('opening the document a succeeded root came from, as history', () => {
  it('opens the exact window of the old id (not the document it is succeeded by), carrying the Q&A tab as its history', () => {
    onTestFinished(closeAllDocumentWindows)
    openDocument(ROOT_R, 'view', { exact: true, target: targetOf(bOn({ ownership: 'v01', viewMode: null })) })
    const [win] = documentWindowList()
    expect(win).toMatchObject({ id: `exact:${ROOT_R}`, docId: ROOT_R, shown: ROOT_R, exact: true, mode: 'view' })
    expect(win.aside?.component).toBe(QnaTab)
    expect(win.aside?.props).toMatchObject({ history: true, target: { docId: ROOT_R, flowId: FLOW } })

    // Without options a document opens as before: the usual window, following its chain, no part.
    openDocument(ROOT_R)
    expect(documentWindowList()[1]).toMatchObject({ id: ROOT_R, exact: false, aside: null })
  })

  it('reads the questions of the old id and shows no question line', async () => {
    const wrapper = await mountHistory()
    expect(apiFake.requests.map((request) => request.path)).toContain(`/api/v1/q/${ROOT_R}`)
    expect(wrapper.findAll('[data-test="qna-item"]').map((item) => item.attributes('data-item'))).toEqual(['11', '12'])
    expect(wrapper.find('[data-test="qna-ask"]').exists()).toBe(false)
  })

  it('opens a question in a read-only window: the question, its options and its answer, no form and no AI line', async () => {
    const wrapper = await mountHistory()
    await wrapper.get('[data-test="qna-item"][data-item="11"] [data-test="qna-open"]').trigger('click')
    await settle(2)
    expect(inBody('[data-test="qna-window"]')?.getAttribute('data-item')).toBe('11')
    expect(inBody('[data-test="qna-window-body"]')?.textContent).toBe('범위가 어디까지입니까?')
    expect(inBody('[data-test="qna-window-form"]')).toBeNull()
    expect(inBody('[data-test="qna-window-ai"]')).toBeNull()
    expect(inBody('[data-test="qna-window-mode"]')?.textContent).toBe('읽기 전용')
    // The stored options stay readable; no body line in history (the badge says it).
    expect(inBody('[data-test="qna-window-options"]')?.textContent).toBe('선택지: 전체')
    expect(inBody('[data-test="qna-window-blocked"]')).toBeNull()

    // Answers are read in the ↗ window (the list line keeps who asked only).
    await wrapper.get('[data-test="qna-item"][data-item="12"] [data-test="qna-open"]').trigger('click')
    await settle(2)
    expect(inBody('[data-test="qna-window"][data-item="12"] [data-test="qna-window-answer"] .inspector-qna-text')?.textContent).toBe('로그인')
  })

  it('keeps the answer form in the ↗ window of the live document, with its document body there', async () => {
    const server = kindSwitchServer({ quietReads: true })
    server.qa = thread
    onTestFinished(closeAllQnaWindows)
    const target = {
      ...targetOf(bOn(UNASSIGNED)),
      docId: ROOT_R,
      cardDocuments: [{ slot: 'requirement', docType: 'R', author: 'human', docId: ROOT_R, title: ROOT_R, status: 'open', docReviewStatus: null, hasBody: true, bodyState: null }],
    }
    // A live tab's ↗ windows are drawn by the Frame's window host, mounted with it here.
    const { wrapper } = await mountApp(QnaTabWithWindows, { props: { target } })
    await settle(2)
    expect(wrapper.find('[data-test="qna-ask"]').exists()).toBe(true)
    await wrapper.get('[data-test="qna-item"][data-item="11"] [data-test="qna-open"]').trigger('click')
    await settle(2)
    expect(inBody('[data-test="qna-window"][data-item="11"] [data-test="qna-window-form"]')).not.toBeNull()
  })
})
