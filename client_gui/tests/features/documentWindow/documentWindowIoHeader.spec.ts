// The document window's header with the upload and download group, as the App Shell mounts it (DocumentWindows): the group
// leads the actions, parted by a line, before the existing icons and hidden while minimized; the bottom bars stay as they
// are; a work plan's header downloads its stored body as `<docId>.json` and offers the plan window's JSON import.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, documentWindowList, openDocumentWindow, setDocumentWindowMinimized } from '@/features/documentWindow'
import { documentIoReadFile, resetDocumentIo } from '@/features/documentWindow/documentIo'
import { setCurrentUser } from '@/core/auth/currentUser'
import { closeAllWorkPlanEditWindows, setWorkPlanEditOpener, workPlanEditWindowList } from '@/features/workPlanWindow/workPlanEditWindows'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import { downloadCapture, type DownloadCapture } from '@testkit/browser/downloadCapture'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import { DOC as WP_DOC, FLOW as WP_FLOW, hiddenPlanBody, readAnswer } from '@testkit/seed/features/workPlanWindow/workPlanFixtures'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const DOC = 'flowgate.v02.0053.0007-T'
const OTHER = 'flowgate.v02.0053.0008-TR'
const PLAN = WP_DOC
const DOWNLOAD = 'GET /api/v1/document/:doc/download'
const PLAN_READ = 'GET /api/v1/documents/:doc/work-plan'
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
  closeAllWorkPlanEditWindows()
  setWorkPlanEditOpener(null)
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

describe('a work plan’s header: [Download] the stored body, [Upload] the plan window’s JSON import', () => {
  let capture: DownloadCapture
  let planRead: { requests: unknown[] }
  let download: { requests: unknown[] }

  beforeEach(() => {
    store.record(PLAN, { type_code: 'WP', title: '작업계획', status: 'open', is_editable: true, group_id: WP_FLOW })
    capture = downloadCapture()
    planRead = apiFake.on(PLAN_READ, apiFake.ok(readAnswer({ body: hiddenPlanBody() })))
    download = apiFake.on(DOWNLOAD, apiFake.ok('# md'))
  })

  it('[Download]: the stored plan’s body only as <docId>.json, application/json — not the Markdown download', async () => {
    await open(PLAN)
    await waitUntil(() => expect(planRead.requests).toHaveLength(1))
    await click(q(titlebar(PLAN), 'document-io-download'))
    await waitUntil(() => expect(capture.downloads).toHaveLength(1))
    expect(planRead.requests).toHaveLength(2) // one view read, one fresh download read
    expect(download.requests).toHaveLength(0)
    expect(capture.downloads.map((item) => item.filename)).toEqual([`${PLAN}.json`])
    const blob = capture.downloads[0].blob!
    expect(blob.type).toBe('application/json;charset=utf-8')
    expect(await documentIoReadFile(blob)).toBe(`${JSON.stringify(hiddenPlanBody(), null, 2)}\n`)
  })

  it('[Upload] (with the Designer’s opener): the plan window’s [JSON Import]; no text save', async () => {
    apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false, group_id: WP_FLOW }))
    apiFake.on(`GET /api/v1/documents/${PLAN}/work-plan/deploy`, apiFake.ok({
      ok: true, doc_id: PLAN, flow_id: WP_FLOW, ownership: 'graph', wp_node_key: 'gn_wp', wp_revision_no: 2,
      deployable: true, reason: null, deployed_count: 0, target_count: 6, missing_count: 6, orphan_count: 0,
      mismatch_count: 0, cards: [], modes: { first: true, add: false, cleanup: false },
    }))
    setWorkPlanEditOpener(() => ({ external: () => null }))
    await open(PLAN)
    const up = q(titlebar(PLAN), 'document-io-upload') as HTMLButtonElement
    expect(up.disabled).toBe(false)
    expect(up.getAttribute('title')).toBe('JSON 가져오기')
    await click(up)
    expect(workPlanEditWindowList().map((win) => [win.docId, win.request.projectId, win.request.groupId, win.request.initialMode])).toEqual([
      [PLAN, 'flowgate', WP_FLOW, 'import'],
    ])
    expect(store.saves()).toEqual([])
    // the plan window opens on its import (its own JSON file input)
    await waitUntil(() => expect(document.body.querySelector('[data-test="wp-json-window"]')?.getAttribute('data-mode')).toBe('import'))
  })

  it('without a Designer to tell the Flow’s verdict the [Upload] stays, off as locked', async () => {
    await open(PLAN)
    const up = q(titlebar(PLAN), 'document-io-upload') as HTMLButtonElement
    expect(up.disabled).toBe(true)
    expect(up.dataset.reason).toBe('locked')
    expect(up.getAttribute('title')).toBe('지금은 작업계획을 편집할 수 없어 가져올 수 없습니다.')
    await click(up)
    expect(workPlanEditWindowList()).toHaveLength(0)
    expect(store.saves()).toEqual([])
  })

  it('a work plan’s body view still offers the text edit', async () => {
    setCurrentUser({ username: 'worker', email: null, isAdmin: false })
    await open(PLAN)
    expect(q(bar(PLAN, 'viewer'), 'document-window-edit')).not.toBeNull()
    expect(documentWindowList().map((win) => win.docId)).toEqual([PLAN])
  })
})
