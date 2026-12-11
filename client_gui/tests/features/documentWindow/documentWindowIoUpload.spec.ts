// The document window with the upload and download, as the App Shell mounts it (DocumentWindows): the upload's hold of
// unsaved text, the guard (no edit entry, no input, no save; an Inspector edit request opens the view), the reflect into a
// clean editor (the uploaded text is the base and a later save edits it), the release on every end, other documents
// untouched, the fixed target across a supersede; the download of the stored file and its refusals.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, documentWindowList, openDocumentWindow } from '@/features/documentWindow'
import { documentIoGuarded, documentIoHasUnresolved, resetDocumentEditRegistry } from '@/features/documentWindow/documentEditRegistry'
import { documentIoDownload, documentIoNotices, documentIoUpload, resetDocumentIo } from '@/features/documentWindow/documentIo'
import { openDocument } from '@/features/designer/inspector/openDocument'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import { mountApp } from '@testkit/mount/mountApp'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { connectionLost } from '@shared/connectionStatus'
import { setCurrentUser } from '@/core/auth/currentUser'
import { signedIn } from '@testkit/network/signedIn'

const DOC = 'flowgate.v02.0053.0007-T'
const NEXT = 'flowgate.v02.0053.0009-T'
const OTHER = 'flowgate.v02.0053.0008-TR'
const DOWNLOAD = 'GET /api/v1/document/:doc/download'
const PLAN_READ = 'GET /api/v1/documents/:doc/work-plan'

const OLD = '---\ntitle: 옛 제목\n---\n# 옛 본문\n'
const NEW = '---\ntitle: 새 제목\n---\n# 새 본문\n'

const http = (status: number) => ({ isAxiosError: true, response: { status, data: { error: { code: status === 403 ? 'permission_denied' : 'internal_error', params: {} } } } })
const md = (text: string) => new File([text], 'upload.md', { type: 'text/markdown' })
const upload = (docId: string, text: string, pick?: Promise<File | null>) =>
  documentIoUpload(docId, { card: cardContext(docId), pick: () => pick ?? Promise.resolve(md('x')), read: () => Promise.resolve(text) })

let store: DocumentWindowStore
let download: RouteHandle
let clock: FakeClock

beforeEach(async () => {
  clock = fakeClock()
  signedIn({ username: 'worker', admin: false })
  setCurrentUser({ username: 'worker', email: null, isAdmin: false })
  apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
  closeAllDocumentWindows()
  resetDocumentEditRegistry()
  resetDocumentIo()
  store = documentWindowStore()
  store.files.set(DOC, OLD)
  store.files.set(OTHER, '# 다른 문서\n')
  store.files.set(NEXT, '# 이어진 문서\n')
  store.record(DOC, { type_code: 'T', title: '작업지시', status: 'open' })
  store.record(OTHER, { type_code: 'TR', title: '다른 문서', status: 'open' })
  store.record(NEXT, { type_code: 'T', title: '이어진 문서', status: 'open' })
  download = apiFake.on(DOWNLOAD, apiFake.ok(OLD, 200, { 'content-disposition': 'attachment; filename="0007-T_document.md"' }))
  await mountApp(DocumentWindows, { locale: 'ko' })
})

afterEach(async () => {
  closeAllDocumentWindows()
  await restoreConnection(clock)
  for (const docId of [DOC, NEXT, OTHER]) {
    if (documentIoHasUnresolved(docId)) {
      await documentIoUpload(docId)
      expect(documentIoHasUnresolved(docId)).toBe(false)
    }
  }
  await clock.advance(1000)
  clock.restore()
  setCurrentUser(null)
  resetDocumentEditRegistry()
  resetDocumentIo()
  document.body.querySelectorAll('.ui-modal-overlay').forEach((node) => node.remove())
})

// --- DOM helpers (the windows are teleported to <body>) ---------------------------------------------------

const panels = () => [...document.body.querySelectorAll<HTMLElement>('.ui-modeless-panel')]
function panelOf(docId: string): HTMLElement {
  const panel = panels().find((node) => node.querySelector(`[data-test="document-window"][data-doc="${docId}"]`))
  if (!panel) throw new Error(`no window for ${docId}`)
  return panel
}
const q = (root: ParentNode, id: string) => root.querySelector<HTMLElement>(`[data-test="${id}"]`)
const titlebar = (docId: string) => panelOf(docId).querySelector<HTMLElement>('.ui-modeless-titlebar')!
const bar = (docId: string, mode: 'viewer' | 'editor') => panelOf(docId).querySelector<HTMLElement>(`.document-window-${mode}-bar`)!
const area = (docId: string) => q(panelOf(docId), 'document-window-textarea') as HTMLTextAreaElement | null
const notices = () => documentIoNotices().map((item) => item.key)
const toastText = () => document.body.querySelector('.ui-toast-host')?.textContent ?? ''
const saveButton = (docId: string) => q(bar(docId, 'editor'), 'document-window-save') as HTMLButtonElement
const editButton = (docId: string) => q(bar(docId, 'viewer'), 'document-window-edit') as HTMLButtonElement
async function click(node: HTMLElement | null) {
  if (!node) throw new Error('nothing to click')
  node.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await settle(3)
}
async function type(docId: string, value: string) {
  const node = area(docId)!
  node.value = value
  node.dispatchEvent(new Event('input', { bubbles: true }))
  await settle(3)
}
async function open(docId: string, mode: 'view' | 'edit' = 'view'): Promise<HTMLElement> {
  openDocumentWindow(docId, mode, { card: cardContext(docId) })
  await waitUntil(() => mode === 'edit' ? area(docId) : q(panelOf(docId), 'md-viewer-content'))
  await settle(3)
  return panelOf(docId)
}

describe('upload: unsaved text is held', () => {
  it('a dirty editor holds the upload: the draft stays, nothing saved', async () => {
    await open(DOC, 'edit')
    await type(DOC, '# 고치는 중\n')
    await upload(DOC, NEW)
    await settle(3)
    expect(notices()).toEqual(['upload_hold'])
    expect(toastText()).toContain('저장하지 않은 편집 내용이 있습니다')
    expect(area(DOC)!.value).toBe('# 고치는 중\n')
    expect(store.saves()).toEqual([])
  })

  it('race: the editor turns dirty while the file is picked → held at check 2, the draft stays', async () => {
    await open(DOC, 'edit')
    const pick = deferred<File | null>()
    const run = upload(DOC, NEW, pick.promise)
    await type(DOC, '# 고르는 동안 입력\n')
    pick.resolve(md(NEW))
    await run
    await settle(3)
    expect(notices()).toEqual(['upload_hold'])
    expect(area(DOC)!.value).toBe('# 고르는 동안 입력\n')
    expect(area(DOC)!.hasAttribute('readonly')).toBe(false)
    expect(store.saves()).toEqual([])
  })
})

describe('upload: the guard', () => {
  it.fails('product bug: the upload guard hides an open clean editor instead of keeping it read only', async () => {
    await open(DOC, 'edit')
    const read = deferred<string>()
    const run = documentIoUpload(DOC, { card: cardContext(DOC), pick: async () => md(NEW), read: () => read.promise })
    try {
      await settle(3)
      expect(documentIoGuarded(DOC)).toBe(true)
      expect(area(DOC)).not.toBeNull()
      expect(area(DOC)!.hasAttribute('readonly')).toBe(true)
      // Ctrl+S does not save either.
      area(DOC)!.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true }))
      await settle(3)
      expect(store.saves()).toEqual([])
    } finally {
      read.resolve(NEW)
      await run
    }
  })

  it('while guarded the save and upload buttons are disabled, then editing resumes', async () => {
    await open(DOC, 'edit')
    const read = deferred<string>()
    const run = documentIoUpload(DOC, { card: cardContext(DOC), pick: async () => md(NEW), read: () => read.promise })
    try {
      await settle(3)
      expect(documentIoGuarded(DOC)).toBe(true)
      expect(saveButton(DOC).disabled).toBe(true)
      expect(saveButton(DOC).getAttribute('title')).toBe('업로드 처리 중')
      expect((q(titlebar(DOC), 'document-io-upload') as HTMLButtonElement).disabled).toBe(true)
      expect(q(titlebar(DOC), 'document-io-upload')!.getAttribute('title')).toBe('업로드 처리 중')
      expect(q(titlebar(DOC), 'document-io-upload')!.querySelector('.document-io-spinner')).not.toBeNull()
      await click(saveButton(DOC))
      expect(store.saves()).toEqual([])
      // [취소] still works (a clean editor has nothing to lose).
      expect((q(bar(DOC, 'editor'), 'document-window-cancel') as HTMLButtonElement).disabled).toBe(false)
    } finally {
      read.resolve(NEW)
      await run
    }
    await settle(3)
    expect(area(DOC)!.hasAttribute('readonly')).toBe(false)
    expect(saveButton(DOC).disabled).toBe(false)
  })

  it('a view window: [Edit] is disabled while guarded and the Inspector’s edit request opens the view', async () => {
    await open(DOC)
    const read = deferred<string>()
    const run = documentIoUpload(DOC, { card: cardContext(DOC), pick: async () => md(NEW), read: () => read.promise })
    await settle(3)
    expect(editButton(DOC).disabled).toBe(true)
    expect(editButton(DOC).getAttribute('title')).toBe('업로드 처리 중')
    await click(editButton(DOC))
    openDocument(DOC, 'edit', { card: cardContext(DOC) })
    await settle(3)
    expect(documentWindowList().map((win) => [win.docId, win.mode])).toEqual([[DOC, 'view']])
    read.resolve(NEW)
    await run
    await settle(3)
    expect(editButton(DOC).disabled).toBe(false)
    openDocument(DOC, 'edit', { card: cardContext(DOC) })
    await settle(3)
    expect(documentWindowList().map((win) => [win.docId, win.mode])).toEqual([[DOC, 'edit']])
  })

  it('a window of another document is not guarded nor reflected', async () => {
    await open(OTHER, 'edit')
    await open(DOC)
    const before = store.contentReads(OTHER)
    const read = deferred<string>()
    const run = documentIoUpload(DOC, { card: cardContext(DOC), pick: async () => md(NEW), read: () => read.promise })
    await settle(3)
    expect(area(OTHER)!.hasAttribute('readonly')).toBe(false)
    expect(saveButton(OTHER).disabled).toBe(false)
    read.resolve(NEW)
    await run
    await settle(3)
    expect(store.contentReads(OTHER)).toBe(before)
    expect(store.files.get(OTHER)).toBe('# 다른 문서\n')
  })

  it('an editor entered while guarded (another way in) waits for the release, then reads', async () => {
    await open(DOC)
    const read = deferred<string>()
    const run = documentIoUpload(DOC, { card: cardContext(DOC), pick: async () => md(NEW), read: () => read.promise })
    await settle(3)
    // Not the [편집] button: an edit open of the window list itself.
    openDocumentWindow(DOC, 'edit', { card: cardContext(DOC) })
    await settle(3)
    expect(q(panelOf(DOC), 'document-window-editor-loading')).not.toBeNull()
    read.resolve('   ')
    await run
    await settle(3)
    expect(notices()).toEqual(['upload_empty'])
    expect(area(DOC)!.value).toBe('# 옛 본문\n')
  })
})

describe('upload: the reflect', () => {
  it('success: a clean editor takes the new base and text, stays clean; a later save edits the uploaded body', async () => {
    await open(DOC, 'edit')
    expect(area(DOC)!.value).toBe('# 옛 본문\n')
    await upload(DOC, NEW)
    await settle(3)
    expect(store.files.get(DOC)).toBe(NEW)
    expect(area(DOC)!.value).toBe('# 새 본문\n')
    expect(notices()).toEqual(['upload_done'])
    expect(toastText()).toContain('파일 내용으로 문서를 교체했습니다')
    // Clean: the later edit saves the uploaded body with its frontmatter.
    await type(DOC, '# 새 본문\n\n덧붙임\n')
    await click(saveButton(DOC))
    expect(store.files.get(DOC)).toBe('---\ntitle: 새 제목\n---\n# 새 본문\n\n덧붙임\n')
  })

  it('success: a view window reads the new body', async () => {
    await open(DOC)
    expect(q(panelOf(DOC), 'md-viewer-content')!.textContent).toContain('옛 본문')
    await upload(DOC, NEW)
    await clock.advance(1000)
    await waitUntil(() => expect(q(panelOf(DOC), 'md-viewer-content')!.textContent).toContain('새 본문'))
  })

  it('a refused save (403): the clean editor reads the server again, the guard ends, editing works again', async () => {
    await open(DOC, 'edit')
    store.files.set(DOC, NEW) // the server holds something else than the editor read (e.g. saved elsewhere)
    store.saveFailures.push(http(403))
    await upload(DOC, '# 업로드\n')
    await settle(3)
    expect(notices()).toEqual(['save.forbidden'])
    expect(area(DOC)!.value).toBe('# 새 본문\n')
    expect(area(DOC)!.hasAttribute('readonly')).toBe(false)
    expect(documentIoGuarded(DOC)).toBe(false)
    expect((q(titlebar(DOC), 'document-io-upload') as HTMLButtonElement).getAttribute('title')).toBe('권한 없음')
  })

  it('a save without an answer that was stored after all: the editor shows the stored upload (not the old base)', async () => {
    await open(DOC, 'edit')
    store.files.set(DOC, NEW)
    store.saveFailures.push({ isAxiosError: true })
    const work = upload(DOC, NEW)
    await waitUntil(() => connectionLost.value)
    await restoreConnection(clock)
    await work
    await settle(3)
    expect(notices()).toEqual(['save.uncertain'])
    expect(documentIoHasUnresolved(DOC)).toBe(true)
    expect(area(DOC)!.value).toBe('# 새 본문\n')
  })

  it('cancelled pick: nothing changes, the editor keeps its text', async () => {
    await open(DOC, 'edit')
    await documentIoUpload(DOC, { card: cardContext(DOC), pick: async () => null })
    await settle(3)
    expect(area(DOC)!.value).toBe('# 옛 본문\n')
    expect(area(DOC)!.hasAttribute('readonly')).toBe(false)
    expect(notices()).toEqual([])
  })

  it('the window closed while guarded: the upload ends and the guard is released', async () => {
    await open(DOC)
    const read = deferred<string>()
    const run = documentIoUpload(DOC, { card: cardContext(DOC), pick: async () => md(NEW), read: () => read.promise })
    await settle(3)
    await click(q(bar(DOC, 'viewer'), 'document-window-close'))
    expect(panels()).toHaveLength(0)
    read.resolve(NEW)
    await run
    expect(documentIoGuarded(DOC)).toBe(false)
    expect(store.files.get(DOC)).toBe(NEW)
    expect(notices()).toEqual(['upload_done'])
  })

  it('a supersede while the file is picked: the save goes to the document fixed at the press; the moved window is not guarded', async () => {
    await open(DOC)
    const pick = deferred<File | null>()
    const run = upload(DOC, NEW, pick.promise)
    store.record(DOC, { superseded_by: NEXT })
    openDocumentWindow(DOC) // a second open request reads the chain again
    await waitUntil(() => expect(documentWindowList()[0].shown).toBe(NEXT))
    pick.resolve(md(NEW))
    await run
    await settle(3)
    expect(store.saves()).toEqual([[DOC, NEW]])
    expect(store.files.get(NEXT)).toBe('# 이어진 문서\n')
    expect(editButton(DOC).disabled).toBe(false)
  })
})

describe('upload: a document that is not a work plan', () => {
  it('keeps the upload hint and the save of its text; the work plan is never read', async () => {
    const plan = apiFake.on(PLAN_READ, httpError(404))
    await open(DOC)
    expect(q(titlebar(DOC), 'document-io-upload')!.getAttribute('title')).toBe('파일 내용으로 문서 전체를 교체')
    await upload(DOC, NEW)
    await settle(3)
    expect(store.saves()).toEqual([[DOC, NEW]])
    expect(plan.requests).toHaveLength(0)
  })
})

describe('download: the server’s file', () => {
  it('the header button downloads the server’s file of the shown document; unsaved text is not in it and is told', async () => {
    const capture = downloadCapture()
    await open(DOC, 'edit')
    await type(DOC, '# 저장 안 한 내용\n')
    await click(q(titlebar(DOC), 'document-io-download'))
    await waitUntil(() => expect(capture.downloads).toHaveLength(1))
    expect(download.requests).toHaveLength(1)
    expect(capture.downloads[0].filename).toBe('0007-T_document.md')
    expect(notices()).toEqual(['download_unsaved_excluded'])
    expect(area(DOC)!.value).toBe('# 저장 안 한 내용\n')
  })

  it('a download never rejects (404, then the document read 403 → No permission)', async () => {
    await open(DOC)
    apiFake.on(DOWNLOAD, httpError(404))
    store.denied.set(DOC, 403)
    await expect(documentIoDownload(DOC, { save: vi.fn() })).resolves.toBeUndefined()
    await settle(3)
    expect(notices()).toEqual(['download.forbidden'])
    expect((q(titlebar(DOC), 'document-io-download') as HTMLButtonElement).disabled).toBe(true)
  })
})
