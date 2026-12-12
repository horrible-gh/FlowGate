// A report opened before its run follows the result that superseded it: the run's end names the result, the window
// shows, edits and saves the result, a window already open on the result is the one kept, and unsaved editor text keeps
// its document.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, documentWindowList, openDocumentWindow } from '@/features/documentWindow'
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
/** The run result that supersedes EMPTY_REPORT (a different document id). */
const RESULT = 'flowgate.v02.0053.0012-TR'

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
  // F-card revision API allows a readable empty body, not a missing file.
  store.files.set(EMPTY_REPORT, '')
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
const shownOf = (docId: string) => q(panelOf(docId), 'document-window')!.getAttribute('data-shown')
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

/**
 * The server's run result path: a new result document is written, the card line is rebound to it and the empty report is
 * marked superseded by it (its own body stays empty); then the run's end is broadcast: ai_invoke_finished naming the
 * result, group_view_refresh naming the Flow.
 */
function runResultSupersedes(empty: string, result: string, body: string): void {
  store.files.set(result, withFront(body))
  store.record(result, { title: '작업레포트 — T#3', status: 'open', doc_review_status: 'pending_review' })
  store.records.set(empty, { ...store.records.get(empty)!, superseded_by: result })
  store.cards.bindings.set(empty, result)
  frames.emit('ai_invoke_finished', {
    docId: OTHER,
    groupId: FLOW,
    payload: { doc_ref: OTHER, group_id: FLOW, outcome: 'reached', reached_doc_ids: [result] },
  })
  frames.emit('group_view_refresh', { docId: OTHER, groupId: FLOW, payload: { group_id: FLOW, reason: 'ai_invoke_finished' } })
}

describe('a report opened before its run follows the result that superseded it', () => {
  it('shows the result body, title and state after the run end, and again when the report is opened again', async () => {
    await open(EMPTY_REPORT)
    expect(bodyText(EMPTY_REPORT)).toBe('')
    expect(tone(EMPTY_REPORT)).toBe('neutral')

    runResultSupersedes(EMPTY_REPORT, RESULT, '# AI 결과\n\n채워진 본문.\n')
    await settleWindow()

    // The report's own file is still empty: what shows is the result document.
    expect(store.files.get(EMPTY_REPORT)).toBe('')
    expect(shownOf(EMPTY_REPORT)).toBe(RESULT)
    expect(h1(EMPTY_REPORT)).toBe('AI 결과')
    expect(bodyText(EMPTY_REPORT)).toContain('채워진 본문.')
    expect(q(panelOf(EMPTY_REPORT), 'document-window-title')!.textContent).toBe('작업레포트 — T#3')
    expect(tone(EMPTY_REPORT)).toBe('warning')
    expect(store.contentReads(RESULT)).toBeGreaterThan(0)

    // Opening the report again (its card line, an old link) stays on the result.
    openDocumentWindow(EMPTY_REPORT)
    await settleWindow()
    expect(documentWindowList()).toHaveLength(1)
    expect(h1(EMPTY_REPORT)).toBe('AI 결과')
    // So does opening the result itself: the same window, not a second one.
    openDocumentWindow(RESULT)
    await settleWindow()
    expect(documentWindowList().map((win) => [win.docId, win.shown])).toEqual([[EMPTY_REPORT, RESULT]])
  })

  it('a later ✎ edits and saves the result, never the superseded report', async () => {
    await open(EMPTY_REPORT)
    runResultSupersedes(EMPTY_REPORT, RESULT, '# AI 결과\n')
    await settleWindow()

    await click(q(panelOf(EMPTY_REPORT), 'document-window-edit'))
    expect(textarea(EMPTY_REPORT).value).toBe('# AI 결과\n')
    await type(EMPTY_REPORT, '# AI 결과\n\n고침\n')
    await click(q(panelOf(EMPTY_REPORT), 'document-window-save'))

    expect(store.saves()).toEqual([[RESULT, withFront('# AI 결과\n\n고침\n')]])
    await settleWindow()
    expect(bodyText(EMPTY_REPORT)).toContain('고침')
  })

  it('a clean editor opened on the empty report moves to the result', async () => {
    await open(EMPTY_REPORT, 'edit')
    expect(textarea(EMPTY_REPORT).value).toBe('')
    runResultSupersedes(EMPTY_REPORT, RESULT, '# AI 결과\n')
    await settleWindow()

    expect(shownOf(EMPTY_REPORT)).toBe(RESULT)
    expect(textarea(EMPTY_REPORT).value).toBe('# AI 결과\n')
    await type(EMPTY_REPORT, '# AI 결과\n덧붙임\n')
    await click(q(panelOf(EMPTY_REPORT), 'document-window-save'))
    expect(store.saves()).toEqual([[RESULT, withFront('# AI 결과\n덧붙임\n')]])
  })

  it('unsaved editor text keeps its document; dropping it shows the result', async () => {
    await open(EMPTY_REPORT, 'edit')
    await type(EMPTY_REPORT, '쓰던 글\n')
    runResultSupersedes(EMPTY_REPORT, RESULT, '# AI 결과\n')
    await settleWindow()

    expect(textarea(EMPTY_REPORT).value).toBe('쓰던 글\n')
    expect(shownOf(EMPTY_REPORT)).toBe(EMPTY_REPORT)
    expect(store.saves()).toEqual([])

    await click(q(panelOf(EMPTY_REPORT), 'document-window-cancel'))
    await click([...document.body.querySelectorAll<HTMLElement>('.ui-confirm-actions .ui-btn')][1]!)
    await settleWindow()
    expect(shownOf(EMPTY_REPORT)).toBe(RESULT)
    expect(h1(EMPTY_REPORT)).toBe('AI 결과')
  })

  it('a window already open on the result is the one kept (no second window of the same document)', async () => {
    await open(EMPTY_REPORT)
    // The result exists already (e.g. opened from another card line) and has its own window.
    store.files.set(RESULT, withFront('# AI 결과\n'))
    store.record(RESULT, { title: '작업레포트 — T#3', status: 'open', doc_review_status: 'pending_review' })
    await open(RESULT, 'edit')
    await type(RESULT, '# AI 결과\n결과 창에서 쓰는 중\n')
    expect(documentWindowList()).toHaveLength(2)

    runResultSupersedes(EMPTY_REPORT, RESULT, '# AI 결과\n')
    await settleWindow()

    expect(documentWindowList().map((win) => [win.docId, win.shown, win.mode])).toEqual([[RESULT, RESULT, 'edit']])
    expect(textarea(RESULT).value).toBe('# AI 결과\n결과 창에서 쓰는 중\n')
  })

  it('a result that is itself superseded (its next revision) is followed to the end of the chain', async () => {
    const NEXT = 'flowgate.v02.0053.0014-TR'
    await open(EMPTY_REPORT)
    runResultSupersedes(EMPTY_REPORT, RESULT, '# 첫 결과\n')
    await settleWindow()
    expect(h1(EMPTY_REPORT)).toBe('첫 결과')

    store.files.set(NEXT, withFront('# 다시 낸 결과\n'))
    store.record(NEXT, { title: '작업레포트 — T#3', status: 'open', doc_review_status: 'revised' })
    store.records.set(RESULT, { ...store.records.get(RESULT)!, superseded_by: NEXT })
    frames.emit('group_view_refresh', { groupId: FLOW, payload: { group_id: FLOW, reason: 'ai_invoke_finished' } })
    await settleWindow()

    expect(shownOf(EMPTY_REPORT)).toBe(NEXT)
    expect(h1(EMPTY_REPORT)).toBe('다시 낸 결과')
  })

  it("another Flow's refresh reads nothing; a cancelled result is not followed", async () => {
    await open(EMPTY_REPORT)
    const recordReads = store.recordReads(EMPTY_REPORT)
    frames.emit('group_view_refresh', { groupId: 'flowgate.v02.0052', payload: { group_id: 'flowgate.v02.0052' } })
    await settleWindow()
    expect(store.recordReads(EMPTY_REPORT)).toBe(recordReads)

    store.record(RESULT, { title: '취소됨', status: 'cancelled' })
    store.records.set(EMPTY_REPORT, { ...store.records.get(EMPTY_REPORT)!, superseded_by: RESULT })
    frames.emit('group_view_refresh', { groupId: FLOW, payload: { group_id: FLOW } })
    await settleWindow()
    // The title/chain and the upload/download controls each refresh their own record.
    expect(store.recordReads(EMPTY_REPORT)).toBe(recordReads + 2)
    expect(shownOf(EMPTY_REPORT)).toBe(EMPTY_REPORT)
  })
})
