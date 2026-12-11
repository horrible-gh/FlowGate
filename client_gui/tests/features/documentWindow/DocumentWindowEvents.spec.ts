// An open document window follows the server through the real project event hub: the report that opened empty shows
// what the AI wrote once its update arrives, a review elsewhere moves the title line, an editor keeps its unsaved text,
// reopening or a reconnect reads again, and one stream subscription per window is dropped when the window closes.
// An open window also reads again on a period, for writes that send no event at all.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, documentWindowList, openDocumentWindow } from '@/features/documentWindow'
import { DOCUMENT_WINDOW_POLL_MS, DOCUMENT_WINDOW_REFRESH_COALESCE_MS } from '@/features/documentWindow/useDocumentWindowEvents'
import { setCurrentUser } from '@/core/auth/currentUser'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, withFront, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const FLOW = 'flowgate.v02.0053'
const REPORT = 'flowgate.v02.0053.0007-TR'
const EMPTY_REPORT = 'flowgate.v02.0053.0009-TR'
const OTHER = 'flowgate.v02.0053.0008-T'

let store: DocumentWindowStore
let frames: ProjectEventFrames
let clock: FakeClock

beforeEach(async () => {
  closeAllDocumentWindows()
  setCurrentUser({ username: 'worker', email: null, isAdmin: false })
  clock = fakeClock()
  frames = projectEventFrames(eventSourceFake())
  store = documentWindowStore()
  store.files.set(REPORT, withFront('# 처음\n'))
  store.record(REPORT, { title: '작업레포트 — T#2', status: 'open', doc_review_status: 'pending_review' })
  store.record(EMPTY_REPORT, { title: '레포트', status: 'draft', doc_review_status: null })
  store.record(OTHER, { type_code: 'T', title: '작업지시', status: 'open', doc_review_status: null })
  await mountApp(DocumentWindows, {})
})

afterEach(() => {
  closeAllDocumentWindows()
  setCurrentUser(null)
})

// --- helpers (the windows are teleported to <body>) ----------------------------------------------------

function panelOf(docId: string): HTMLElement {
  const panel = [...document.body.querySelectorAll<HTMLElement>('.ui-modeless-panel')].find((node) =>
    node.querySelector(`[data-test="document-window"][data-doc="${docId}"]`),
  )
  if (!panel) throw new Error(`no window for ${docId}`)
  return panel
}
const q = (root: ParentNode, id: string) => root.querySelector<HTMLElement>(`[data-test="${id}"]`)
const bodyText = (docId: string) => q(panelOf(docId), 'md-viewer-content')?.textContent ?? null
const tone = (docId: string) => q(panelOf(docId), 'document-window-dot')!.getAttribute('data-tone')
const h1 = (docId: string) => q(panelOf(docId), 'md-viewer-content')?.querySelector('h1')?.textContent ?? null
const textarea = (docId: string) => q(panelOf(docId), 'document-window-textarea') as HTMLTextAreaElement

async function click(node: HTMLElement | null): Promise<void> {
  if (!node) throw new Error('nothing to click')
  node.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await settle(3)
}

async function type(docId: string, text: string): Promise<void> {
  const area = textarea(docId)
  area.value = text
  area.dispatchEvent(new Event('input', { bubbles: true }))
  await settle(3)
}

/** Opens a window and lets its first reads and its stream subscription land; the server accepts the stream. */
async function open(docId: string, mode: 'view' | 'edit' = 'view'): Promise<HTMLElement> {
  openDocumentWindow(docId, mode, { card: cardContext(docId) })
  await waitUntil(() => panelOf(docId))
  await settle(3)
  frames.connections().filter((connection) => connection.readyState === 0).forEach((connection) => connection.open())
  return panelOf(docId)
}

/** Past the title line coalescing and the MD Viewer's own debounce, then every read answered. */
async function settleWindow(): Promise<void> {
  await clock.advance(400)
  await settle(3)
}

/** The server event of an AI / editor write of the document (inbox edit, documents.py). */
const updated = (docId: string, revision: number): void =>
  frames.emit('document_explorer_refresh', {
    docId,
    groupId: FLOW,
    payload: { operation: 'updated', doc_id: docId, status: 'open', revision_no: revision },
  })

describe('document window follows the server on the v0.2 project event hub', () => {
  it('subscribes once per window to its document project stream and drops it when the window closes', async () => {
    const panel = await open(REPORT)
    const [connection] = frames.connections()
    expect(frames.connections()).toHaveLength(1)
    expect(connection!.url).toContain('project=flowgate')
    expect(frames.listened(connection!, 'document_explorer_refresh')).toBe(1)
    expect(frames.listened(connection!, 'doc_review_status_changed')).toBe(1)
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="close"]'))
    expect(frames.connections()).toHaveLength(0)
  })

  it('a report that opened empty shows what the AI wrote, and its state dot moves, once the update arrives', async () => {
    await open(EMPTY_REPORT)
    expect(bodyText(EMPTY_REPORT)).toBe('')
    expect(tone(EMPTY_REPORT)).toBe('neutral')

    // The AI run writes the report and submits it for review.
    store.files.set(EMPTY_REPORT, withFront('# AI 결과\n\n채워진 본문.\n'))
    store.record(EMPTY_REPORT, { title: '작업레포트 — T#3', status: 'open', doc_review_status: 'pending_review' })
    updated(EMPTY_REPORT, 1)
    await settleWindow()

    expect(h1(EMPTY_REPORT)).toBe('AI 결과')
    expect(bodyText(EMPTY_REPORT)).toContain('채워진 본문.')
    expect(tone(EMPTY_REPORT)).toBe('warning')
    expect(q(panelOf(EMPTY_REPORT), 'document-window-title')!.textContent).toBe('작업레포트 — T#3')
  })

  it('an AI run on the task that wrote the report (ai_invoke_finished, reached_doc_ids) fills the open empty report', async () => {
    await open(EMPTY_REPORT)
    store.files.set(EMPTY_REPORT, withFront('# 작업 실행 결과\n'))
    store.record(EMPTY_REPORT, { title: '레포트', status: 'open', doc_review_status: 'pending_review' })
    // Broadcast to every viewer; its doc_id is the task the run was started on.
    frames.emit('ai_invoke_finished', {
      docId: OTHER,
      groupId: FLOW,
      payload: { doc_ref: OTHER, outcome: 'reached', reached_doc_ids: [EMPTY_REPORT] },
    })
    await settleWindow()

    expect(h1(EMPTY_REPORT)).toBe('작업 실행 결과')
    expect(tone(EMPTY_REPORT)).toBe('warning')
  })

  it('a review elsewhere moves the title line without reading the body; another document event reads nothing', async () => {
    await open(REPORT)
    expect(tone(REPORT)).toBe('warning')
    const contentReads = store.contentReads(REPORT)
    const recordReads = store.recordReads(REPORT)

    frames.emit('doc_review_status_changed', { docId: OTHER, payload: { new_status: 'approved' } })
    updated(OTHER, 3)
    await settleWindow()
    expect(store.recordReads(REPORT)).toBe(recordReads)
    expect(store.contentReads(REPORT)).toBe(contentReads)

    store.record(REPORT, { title: '작업레포트 — T#2', status: 'closed', doc_review_status: 'approved' })
    frames.emit('doc_review_status_changed', { docId: REPORT, payload: { new_status: 'approved' } })
    await settleWindow()
    expect(tone(REPORT)).toBe('success')
    // The title and upload/download controls each refresh their own record, neither reads the body.
    expect(store.recordReads(REPORT)).toBe(recordReads + 2)
    expect(store.contentReads(REPORT)).toBe(contentReads)
  })

  it('an editor keeps its unsaved text when the document changes on the server; the view then shows the server body', async () => {
    const panel = await open(REPORT, 'edit')
    await type(REPORT, '# 처음\n\n저장 안 한 글\n')
    const contentReads = store.contentReads(REPORT)

    store.files.set(REPORT, withFront('# 서버에서 바뀜\n'))
    store.record(REPORT, { title: '작업레포트 — T#2', status: 'open', doc_review_status: 'rejected' })
    updated(REPORT, 2)
    await settleWindow()

    expect(textarea(REPORT).value).toBe('# 처음\n\n저장 안 한 글\n')
    expect(store.contentReads(REPORT)).toBe(contentReads)
    expect(tone(REPORT)).toBe('danger')
    expect(store.saves()).toEqual([])

    // Leaving the editor (Discard) shows what the server has now.
    await click(q(panel, 'document-window-cancel'))
    await click([...document.body.querySelectorAll<HTMLElement>('.ui-confirm-actions .ui-btn')][1]!)
    expect(q(panel, 'md-viewer-content')!.querySelector('h1')!.textContent).toBe('서버에서 바뀜')
  })

  it('opening the window again reads the body and the title line again (an update that was missed)', async () => {
    await open(EMPTY_REPORT)
    expect(store.contentReads(EMPTY_REPORT)).toBe(1)
    expect(store.recordReads(EMPTY_REPORT)).toBe(1)

    store.files.set(EMPTY_REPORT, withFront('# 다시 열어 보임\n'))
    store.record(EMPTY_REPORT, { title: '레포트', status: 'open', doc_review_status: 'approved' })
    openDocumentWindow(EMPTY_REPORT)
    await settleWindow()

    expect(store.contentReads(EMPTY_REPORT)).toBe(2)
    expect(store.recordReads(EMPTY_REPORT)).toBe(2)
    expect(h1(EMPTY_REPORT)).toBe('다시 열어 보임')
    expect(tone(EMPTY_REPORT)).toBe('success')
  })

  it('a reconnect of the stream (events may be missing) reads the body and the title line again', async () => {
    await open(EMPTY_REPORT)
    store.files.set(EMPTY_REPORT, withFront('# 끊긴 사이에 채워짐\n'))
    store.record(EMPTY_REPORT, { title: '레포트', status: 'open', doc_review_status: 'pending_review' })
    frames.reconnect()
    await settleWindow()

    expect(h1(EMPTY_REPORT)).toBe('끊긴 사이에 채워짐')
    expect(tone(EMPTY_REPORT)).toBe('warning')
  })
})

describe('an open window reads again on a period, for writes that send no event', () => {
  /** A save from another tab: the write changes the file and the row, and broadcasts nothing. */
  function savedElsewhere(docId: string, body: string, fields: Record<string, unknown> = {}): void {
    store.files.set(docId, withFront(body))
    store.records.set(docId, { ...store.records.get(docId)!, ...fields })
  }

  it('shows a body saved elsewhere within one period, with no event at all', async () => {
    await open(REPORT)
    expect(h1(REPORT)).toBe('처음')

    savedElsewhere(REPORT, '# 다른 탭에서 저장\n', { doc_review_status: 'approved' })
    await clock.advance(DOCUMENT_WINDOW_POLL_MS - 1)
    expect(h1(REPORT)).toBe('처음')
    await clock.advance(1 + DOCUMENT_WINDOW_REFRESH_COALESCE_MS + 200)
    await settle(3)

    expect(h1(REPORT)).toBe('다른 탭에서 저장')
    expect(tone(REPORT)).toBe('success')
  })

  it('also follows a supersede link that arrived without any event', async () => {
    const RESULT = 'flowgate.v02.0053.0012-TR'
    await open(EMPTY_REPORT)
    store.files.set(RESULT, withFront('# 조용히 바뀐 결과\n'))
    store.record(RESULT, { title: '작업레포트 — T#3', status: 'open', doc_review_status: 'pending_review' })
    store.records.set(EMPTY_REPORT, { ...store.records.get(EMPTY_REPORT)!, superseded_by: RESULT })
    await clock.advance(DOCUMENT_WINDOW_POLL_MS * 2)
    await settle(3)

    expect(h1(EMPTY_REPORT)).toBe('조용히 바뀐 결과')
  })

  it('never replaces unsaved editor text', async () => {
    await open(REPORT, 'edit')
    await type(REPORT, '# 처음\n\n저장 안 한 글\n')
    savedElsewhere(REPORT, '# 다른 탭에서 저장\n')
    await clock.advance(DOCUMENT_WINDOW_POLL_MS * 3)
    await settle(3)

    expect(textarea(REPORT).value).toBe('# 처음\n\n저장 안 한 글\n')
    expect(store.saves()).toEqual([])
  })

  it('reads nothing while minimized and stops when the window closes', async () => {
    const panel = await open(REPORT)
    documentWindowList()[0]!.minimized = true
    await settle(3)
    const contentReads = store.contentReads(REPORT)
    const recordReads = store.recordReads(REPORT)

    await clock.advance(DOCUMENT_WINDOW_POLL_MS * 3)
    await settle(3)
    expect(store.contentReads(REPORT)).toBe(contentReads)
    expect(store.recordReads(REPORT)).toBe(recordReads)

    documentWindowList()[0]!.minimized = false
    await settle(3)
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="close"]'))
    expect(documentWindowList()).toHaveLength(0)
    await clock.advance(DOCUMENT_WINDOW_POLL_MS * 3)
    await settle(3)
    expect(store.contentReads(REPORT)).toBe(contentReads)
    expect(store.recordReads(REPORT)).toBe(recordReads)
  })
})
