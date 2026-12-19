// The document window's header with the upload and download group, as the App Shell mounts it (DocumentWindows): the group
// leads the actions, parted by a line, before the existing icons and hidden while minimized; the bottom bars stay as they
// are.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, openDocumentWindow, setDocumentWindowMinimized } from '@/features/documentWindow'
import { resetDocumentIo } from '@/features/documentWindow/documentIo'
import { setCurrentUser } from '@/core/auth/currentUser'
import { signedIn } from '@testkit/network/signedIn'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const DOC = 'flowgate.v02.0053.0007-T'
const OTHER = 'flowgate.v02.0053.0008-TR'
const OLD = '---\ntitle: 옛 제목\n---\n# 옛 본문\n'

let store: DocumentWindowStore

beforeEach(async () => {
  closeAllDocumentWindows()
  resetDocumentIo()
  signedIn({ username: 'worker', admin: false })
  setCurrentUser({ username: 'worker', email: null, isAdmin: false })
  store = documentWindowStore()
  store.files.set(DOC, OLD)
  store.files.set(OTHER, '# 다른 문서\n')
  store.record(DOC, { type_code: 'T', title: '작업지시', status: 'open' })
  store.record(OTHER, { type_code: 'TR', title: '다른 문서', status: 'open' })
  await mountApp(DocumentWindows, { locale: 'ko' })
})

afterEach(() => {
  closeAllDocumentWindows()
  setCurrentUser(null)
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
async function click(node: HTMLElement | null) {
  if (!node) throw new Error('nothing to click')
  node.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await settle(3)
}
async function open(docId: string, mode: 'view' | 'edit' = 'view'): Promise<HTMLElement> {
  openDocumentWindow(docId, mode, { card: cardContext(docId) })
  await waitUntil(() => panelOf(docId))
  await settle(3)
  return panelOf(docId)
}

describe('header: [Upload][Download] │ [copy / edit][minimize][close]', () => {
  it('the group leads the actions, parted by a line; the existing icons keep their order', async () => {
    await open(DOC)
    const order = [...titlebar(DOC).querySelectorAll('button, [data-test="document-io-divider"]')].map(
      (node) => node.getAttribute('data-test') ?? node.getAttribute('aria-label'),
    )
    expect(order.slice(0, 3)).toEqual(['document-io-upload', 'document-io-download', 'document-io-divider'])
    expect(order.slice(-2)).toEqual(['최소화', '닫기'])
    const up = q(titlebar(DOC), 'document-io-upload')!
    expect(up.getAttribute('aria-label')).toBe('업로드')
    expect(up.getAttribute('title')).toBe('파일 내용으로 문서 전체를 교체')
    expect(q(titlebar(DOC), 'document-io-download')!.getAttribute('aria-label')).toBe('다운로드')
  })

  it('in the editor the group comes before the edit icon; the group acts on the edited document', async () => {
    await open(DOC, 'edit')
    const order = [...titlebar(DOC).querySelectorAll('button')].map((node) => node.getAttribute('data-test') ?? node.getAttribute('aria-label'))
    expect(order).toEqual(['document-io-upload', 'document-io-download', 'document-window-edit', '최소화', '닫기'])
    expect(q(titlebar(DOC), 'document-io')!.getAttribute('data-doc')).toBe(DOC)
  })

  it('minimized: the group is hidden, restore and close stay (the rest of the title bar as before)', async () => {
    await open(DOC)
    const before = [...titlebar(DOC).querySelectorAll('button')].map((node) => node.getAttribute('aria-label'))
    setDocumentWindowMinimized(DOC, true)
    await settle(3)
    expect(q(titlebar(DOC), 'document-io')).toBeNull()
    const after = [...titlebar(DOC).querySelectorAll('button')].map((node) => node.getAttribute('aria-label'))
    expect(after.slice(-2)).toEqual(['복원', '닫기'])
    expect(after.slice(0, -2)).toEqual(before.slice(2, -2))
    setDocumentWindowMinimized(DOC, false)
    await settle(3)
    expect(q(titlebar(DOC), 'document-io')).not.toBeNull()
  })

  it('the bottom bars stay as they are: view [Edit][Close], editor [Cancel][Save][Close]', async () => {
    await open(DOC)
    expect([...bar(DOC, 'viewer').querySelectorAll('button')].map((node) => node.textContent?.trim())).toEqual(['편집', '닫기'])
    await click(q(bar(DOC, 'viewer'), 'document-window-edit'))
    expect([...bar(DOC, 'editor').querySelectorAll('button')].map((node) => node.textContent?.trim())).toEqual(['취소', '저장', '닫기'])
  })

  it('a press on the group does not start a title bar drag (the press stops at the group)', async () => {
    await open(DOC)
    const bubbled = vi.fn()
    titlebar(DOC).addEventListener('mousedown', bubbled)
    q(titlebar(DOC), 'document-io-upload')!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))
    expect(bubbled).not.toHaveBeenCalled()
  })

  it('disabled buttons stay with their reason: No permission (read 403)', async () => {
    store.denied.set(DOC, 403)
    openDocumentWindow(DOC)
    await waitUntil(() => panelOf(DOC))
    await settle(3)
    const up = q(titlebar(DOC), 'document-io-upload') as HTMLButtonElement
    const down = q(titlebar(DOC), 'document-io-download') as HTMLButtonElement
    expect([up.disabled, down.disabled]).toEqual([true, true])
    expect([up.getAttribute('title'), down.getAttribute('title')]).toEqual(['권한 없음', '권한 없음'])
    // The reason is on the wrapper too (a disabled button hears no pointer).
    expect(up.parentElement!.getAttribute('title')).toBe('권한 없음')
  })

  it('a document that is not editable: upload disabled Not editable, download usable', async () => {
    store.record(DOC, { is_editable: false })
    await open(DOC)
    expect((q(titlebar(DOC), 'document-io-upload') as HTMLButtonElement).disabled).toBe(true)
    expect(q(titlebar(DOC), 'document-io-upload')!.getAttribute('title')).toBe('편집 불가 상태')
    expect((q(titlebar(DOC), 'document-io-download') as HTMLButtonElement).disabled).toBe(false)
  })
})
