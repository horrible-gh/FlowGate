// The document window as the App Shell mounts it (DocumentWindows): one modeless window per document in this tab; the
// title line is name, state dot, upload, download, copy, minimize and close; the body is the MD Viewer. ✎ turns the same window to a text
// editor of the body (frontmatter kept aside and put back), Save writes it and goes back to the view, Cancel drops it; unsaved
// text is asked about once. Several windows stack; the same document twice is one window.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, documentWindowList, openDocumentWindow } from '@/features/documentWindow'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import { specAnswer } from '@testkit/seed/features/documentWindow/specialDocumentWindowFixtures'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { waitUntil } from '@testkit/time/waitUntil'

const REPORT = 'flowgate.v02.0053.0007-TR'
const ORDER = 'flowgate.v02.0053.0008-T'
const GONE = 'flowgate.v02.0053.0099-TR'
/** an old TS stored with the instruction role in its title (written while it sat in the instruction slot). */
const OLD_TS = 'flowgate.v02.0053.0012-TS'
const FRONT = '---\ntitle: 작업레포트 — T#2\n---'

let store: DocumentWindowStore

beforeEach(async () => {
  closeAllDocumentWindows()
  signedIn({ username: 'worker', admin: false })
  setCurrentUser({ username: 'worker', email: null, isAdmin: false })
  store = documentWindowStore()
  store.files.set(REPORT, `${FRONT}\n# 결과\n\n본문입니다.\n`)
  store.files.set(ORDER, '# 지시\n')
  store.record(REPORT, { title: '작업레포트 — T#2', status: 'open', doc_review_status: 'pending_review' })
  store.record(ORDER, { type_code: 'T', title: '작업지시 — T#3', status: 'closed', doc_review_status: 'approved' })
  store.record(OLD_TS, { type_code: 'TS', title: '카드 · 테스트 · 지시서', status: 'draft', doc_review_status: null })
  apiFake.on(`GET /api/v1/documents/${OLD_TS}/test-document`, apiFake.ok(specAnswer({ doc_id: OLD_TS, title: '카드 · 테스트 · 지시서' })))
  apiFake.on(`GET /api/v1/documents/${OLD_TS}/test-spec/case-reviews`, apiFake.ok({ doc_id: OLD_TS, cases: [] }))
  await mountApp(DocumentWindows, {})
})

afterEach(() => {
  closeAllDocumentWindows()
  setCurrentUser(null)
  document.body.querySelectorAll('.ui-modal-overlay').forEach((node) => node.remove())
})

// --- DOM helpers (the windows and the confirm dialog are teleported to <body>) -----------------------

const panels = () => [...document.body.querySelectorAll<HTMLElement>('.ui-modeless-panel')]
function panelOf(docId: string): HTMLElement {
  const panel = panels().find((node) => node.querySelector(`[data-test="document-window"][data-doc="${docId}"]`))
  if (!panel) throw new Error(`no window for ${docId}`)
  return panel
}
const q = (root: ParentNode, id: string) => root.querySelector<HTMLElement>(`[data-test="${id}"]`)
async function click(node: HTMLElement | null): Promise<void> {
  if (!node) throw new Error('nothing to click')
  node.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await settle(3)
}
async function type(node: HTMLElement | null, value: string): Promise<void> {
  const area = node as HTMLTextAreaElement
  area.value = value
  area.dispatchEvent(new Event('input', { bubbles: true }))
  await settle(3)
}
const confirmButtons = () => [...document.body.querySelectorAll<HTMLElement>('.ui-confirm-actions .ui-btn')]
const confirmTitle = () => document.body.querySelector('.ui-confirm-title')?.textContent ?? null
const windows = () => documentWindowList().map((win) => [win.docId, win.mode])
/** The view footer's buttons in order. */
const footer = (panel: HTMLElement) =>
  [...q(panel, 'document-window-viewer-bar')!.querySelectorAll('button')].map((button) => button.getAttribute('data-test'))

async function open(docId: string, mode: 'view' | 'edit' = 'view'): Promise<HTMLElement> {
  openDocumentWindow(docId, mode, { card: cardContext(docId) })
  await waitUntil(() => panelOf(docId))
  await settle(3)
  return panelOf(docId)
}

describe('the document window shows its body in the view', () => {
  it('a TS opened from any opener (no card: the document explorer) never shows a stored 「Instruction」 role in its title', async () => {
    openDocumentWindow(OLD_TS)
    await waitUntil(() => panelOf(OLD_TS))
    const panel = panelOf(OLD_TS)
    await waitUntil(() => expect(q(panel, 'document-window-title')!.textContent).toBe('카드 · 테스트 · 시나리오'))
    expect(q(panel, 'document-window-body')!.getAttribute('data-view')).toBe('test')
  })

  it('opens in this tab as a modeless window: name, state dot, upload, download, copy, minimize, close, the MD Viewer as body', async () => {
    const panel = await open(REPORT)
    expect(q(panel, 'document-window-title')!.textContent).toBe('작업레포트 — T#2')
    const dot = q(panel, 'document-window-dot')!
    expect(dot.getAttribute('data-tone')).toBe('warning')
    expect(dot.getAttribute('title')).toBe('검토 중')
    const titlebar = panel.querySelector('.ui-modeless-titlebar')!
    const order = [...titlebar.querySelectorAll('[data-test="document-window-title"], [data-test="document-window-dot"], button')].map(
      (node) => node.getAttribute('data-test') ?? node.getAttribute('aria-label'),
    )
    // The view's [편집] is in the footer; the title line keeps the body copy. The shell's controls are named in ko here.
    expect(order).toEqual(['document-window-title', 'document-window-dot', 'document-io-upload', 'document-io-download', 'md-viewer-copy', '최소화', '닫기'])
    expect(footer(panel)).toEqual(['document-window-edit', 'document-window-close'])
    expect(q(panel, 'document-window-edit')!.textContent!.trim()).toBe('편집')
    expect(q(panel, 'document-window-body')!.getAttribute('data-view')).toBe('markdown')
    expect(q(panel, 'md-viewer-content')!.querySelector('h1')!.textContent).toBe('결과')
    // No browser tab wording, no v0.1 screen, no sign-in talk anywhere in the window.
    expect(panel.textContent).not.toMatch(/새 탭|v0\.1|로그인/)
  })

  it('several documents stack as several windows; the same document again stays one window', async () => {
    await open(REPORT)
    await open(ORDER)
    await open(REPORT)
    expect(panels()).toHaveLength(2)
    expect(windows()).toEqual([[REPORT, 'view'], [ORDER, 'view']])
    expect(q(panelOf(ORDER), 'document-window-dot')!.getAttribute('data-tone')).toBe('success')
  })

  it('minimize folds the window to its title line and keeps it; close removes it', async () => {
    const panel = await open(REPORT)
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="minimize"]'))
    expect(panel.classList.contains('is-minimized')).toBe(true)
    expect(documentWindowList()[0]!.minimized).toBe(true)
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="restore"]'))
    expect(panel.classList.contains('is-minimized')).toBe(false)
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="close"]'))
    expect(panels()).toHaveLength(0)
    expect(windows()).toEqual([])
  })

  it('a document that no longer exists: a short note in place of the body, only [Close]', async () => {
    const panel = await open(GONE)
    await waitUntil(() => expect(q(panel, 'document-window-gone')!.textContent).toBe('문서를 찾을 수 없습니다'))
    expect(footer(panel)).toEqual(['document-window-close'])
  })
})

describe('the document window edits its body in place', () => {
  it('✎ turns the same window to the editor with the body (frontmatter aside); Save writes it back and returns to the view', async () => {
    const panel = await open(REPORT)
    await click(q(panel, 'document-window-edit'))
    expect(windows()).toEqual([[REPORT, 'edit']])
    expect(panels()).toHaveLength(1)
    const area = q(panel, 'document-window-textarea') as HTMLTextAreaElement
    expect(area.value).toBe('# 결과\n\n본문입니다.\n')
    expect(q(panel, 'document-window-edit')!.hasAttribute('disabled')).toBe(true)
    await type(area, '# 결과\n\n고친 본문.\n')
    await click(q(panel, 'document-window-save'))
    expect(store.saves()).toEqual([[REPORT, `${FRONT}\n# 결과\n\n고친 본문.\n`]])
    expect(windows()).toEqual([[REPORT, 'view']])
    expect(q(panel, 'document-window-editor')).toBeNull()
    await waitUntil(() => expect(q(panel, 'md-viewer-content')!.textContent).toContain('고친 본문.'))
    // The title line is read again after a save (the review state may have moved).
    expect(store.recordReads(REPORT)).toBe(2)
  })

  it('Cancel without changes goes back to the view at once', async () => {
    const panel = await open(REPORT, 'edit')
    expect(q(panel, 'document-window-textarea')).not.toBeNull()
    await click(q(panel, 'document-window-cancel'))
    expect(confirmTitle()).toBeNull()
    expect(windows()).toEqual([[REPORT, 'view']])
    expect(store.saves()).toEqual([])
  })

  it('Cancel with unsaved text asks once: Continue editing keeps the text, Discard drops it without saving', async () => {
    const panel = await open(REPORT, 'edit')
    await type(q(panel, 'document-window-textarea'), '저장 안 한 글')
    await click(q(panel, 'document-window-cancel'))
    expect(confirmTitle()).toBe('저장하지 않은 내용을 버릴까요?')
    expect(confirmButtons().map((button) => button.textContent?.trim())).toEqual(['계속 편집', '버리기'])
    await click(confirmButtons()[0]!)
    expect(confirmTitle()).toBeNull()
    expect((q(panel, 'document-window-textarea') as HTMLTextAreaElement).value).toBe('저장 안 한 글')
    await click(q(panel, 'document-window-cancel'))
    await click(confirmButtons()[1]!)
    expect(windows()).toEqual([[REPORT, 'view']])
    expect(store.saves()).toEqual([])
    expect(store.files.get(REPORT)).toBe(`${FRONT}\n# 결과\n\n본문입니다.\n`)
  })

  // The editor bar is [취소] · [저장] · [닫기]; [닫기] takes the × / Esc path, so unsaved text is asked about once.
  it('[Close] in the editor bar: the bar is Cancel, Save, Close; without changes the window closes at once', async () => {
    const panel = await open(REPORT, 'edit')
    const close = q(panel, 'document-window-close')!
    expect(close.textContent?.trim()).toBe('닫기')
    expect([...close.parentElement!.querySelectorAll('button')].map((button) => button.getAttribute('data-test'))).toEqual([
      'document-window-cancel',
      'document-window-save',
      'document-window-close',
    ])
    await click(close)
    expect(confirmTitle()).toBeNull()
    expect(panels()).toHaveLength(0)
    expect(windows()).toEqual([])
    expect(store.saves()).toEqual([])
  })

  it('[Close] with unsaved text asks once: Continue editing keeps the window and the text, Discard closes it without saving', async () => {
    const panel = await open(REPORT, 'edit')
    await type(q(panel, 'document-window-textarea'), '저장 안 한 글')
    await click(q(panel, 'document-window-close'))
    expect(confirmTitle()).toBe('저장하지 않은 내용을 버릴까요?')
    await click(confirmButtons()[0]!)
    expect(confirmTitle()).toBeNull()
    expect(panels()).toHaveLength(1)
    expect((q(panel, 'document-window-textarea') as HTMLTextAreaElement).value).toBe('저장 안 한 글')
    await click(q(panel, 'document-window-close'))
    await click(confirmButtons()[1]!)
    expect(panels()).toHaveLength(0)
    expect(store.saves()).toEqual([])
    expect(store.files.get(REPORT)).toBe(`${FRONT}\n# 결과\n\n본문입니다.\n`)
  })

  it('closing a window with unsaved text asks once; Discard closes it', async () => {
    const panel = await open(REPORT, 'edit')
    await type(q(panel, 'document-window-textarea'), '저장 안 한 글')
    await click(panel.querySelector<HTMLElement>('[data-modeless-action="close"]'))
    expect(confirmTitle()).toBe('저장하지 않은 내용을 버릴까요?')
    expect(panels()).toHaveLength(1)
    await click(confirmButtons()[1]!)
    expect(panels()).toHaveLength(0)
    expect(store.saves()).toEqual([])
  })

  it('a refused save keeps the editor and its text with a short reason (422 not_editable: final approval)', async () => {
    store.saveFailures.push(v2Error(422, 'not_editable', { reason: 'final_approved' }))
    const panel = await open(REPORT, 'edit')
    await type(q(panel, 'document-window-textarea'), '고친 글')
    await click(q(panel, 'document-window-save'))
    expect(windows()).toEqual([[REPORT, 'edit']])
    await waitUntil(() => expect(q(panel, 'document-window-save-error')!.textContent).toBe('최종 승인된 문서라 편집할 수 없습니다'))
    expect((q(panel, 'document-window-textarea') as HTMLTextAreaElement).value).toBe('고친 글')
  })

  it('a 401 is REJECTED: the draft stays, the answer is shown, and after re-authentication the same request (same key) is sent again', async () => {
    sessionStorage.setItem('fg_refresh_token', 'document-refresh')
    const refresh = apiFake.on('POST /auth/refresh', apiFake.ok({ access_token: 'document-refreshed', refresh_token: 'document-refresh-next' }))
    // A token refresh retries the original transport request; the server still rejects it.
    store.saveFailures.push(v2Error(401, 'unauthorized'), v2Error(401, 'unauthorized'))
    const panel = await open(REPORT, 'edit')
    await type(q(panel, 'document-window-textarea'), '고친 글')
    await click(q(panel, 'document-window-save'))
    expect(windows()).toEqual([[REPORT, 'edit']])
    await waitUntil(() => expect(q(panel, 'document-window-save-error')!.getAttribute('data-key')).toBe('unauthorized'))
    expect((q(panel, 'document-window-textarea') as HTMLTextAreaElement).value).toBe('고친 글')
    expect(q(panel, 'document-window-save')!.hasAttribute('disabled')).toBe(false)
    expect(refresh.requests).toHaveLength(1)
    expect(store.cards.calls).toHaveLength(2)
    expect(store.cards.calls[1]).toEqual(store.cards.calls[0])
    // Re-authenticate and explicitly retry the held intent.
    signedIn({ username: 'worker', admin: false, accessToken: 'document-reauthenticated' })
    await click(q(panel, 'document-window-save'))
    expect(store.cards.calls).toHaveLength(3)
    expect(store.cards.calls[2]).toEqual(store.cards.calls[0])
    expect(windows()).toEqual([[REPORT, 'view']])
  })

  it('a 403 token_kind_not_allowed is REJECTED and repeated sending stops until the setting is corrected', async () => {
    store.saveFailures.push(v2Error(403, 'token_kind_not_allowed'))
    const panel = await open(REPORT, 'edit')
    await type(q(panel, 'document-window-textarea'), '고친 글')
    await click(q(panel, 'document-window-save'))
    await waitUntil(() => expect(q(panel, 'document-window-save-error')!.getAttribute('data-key')).toBe('token_kind_not_allowed'))
    expect(q(panel, 'document-window-save')!.hasAttribute('disabled')).toBe(true)
    expect(store.cards.calls).toHaveLength(1)
    expect((q(panel, 'document-window-textarea') as HTMLTextAreaElement).value).toBe('고친 글')
  })

  it('a network failure is uncertain: the draft stays and an explicit save sends the very same request, never a new key', async () => {
    const clock = fakeClock()
    store.saveFailures.push({ isAxiosError: true })
    const panel = await open(REPORT, 'edit')
    await type(q(panel, 'document-window-textarea'), '고친 글')
    await click(q(panel, 'document-window-save'))
    await waitUntil(() => expect(q(panel, 'document-window-save-error')!.getAttribute('data-key')).toBe('network'))
    await type(q(panel, 'document-window-textarea'), '고친 글을 또 고침')
    await click(q(panel, 'document-window-save'))
    // The uncertain request is sent again as it was: the text typed after it is not part of it.
    expect(store.cards.calls).toHaveLength(2)
    expect(store.cards.calls[1]).toEqual(store.cards.calls[0])
    expect(store.cards.calls[1]!.content).toBe(`${FRONT}\n고친 글`)
    await restoreConnection(clock)
  })

  it('a conflict keeps the draft and base, shows the latest apart, and only the explicit adoption of the merged text makes a new intent', async () => {
    store.saveFailures.push(v2Error(409, 'revision_conflict'))
    const panel = await open(REPORT, 'edit')
    await type(q(panel, 'document-window-textarea'), '내 초안')
    await click(q(panel, 'document-window-save'))
    await waitUntil(() => expect(q(panel, 'document-window-conflict')).not.toBeNull())
    expect((q(panel, 'document-window-textarea') as HTMLTextAreaElement).value).toBe('내 초안')
    expect((q(panel, 'document-window-latest') as HTMLTextAreaElement).value).toContain('본문입니다.')
    expect(q(panel, 'document-window-save')!.hasAttribute('disabled')).toBe(true)
    await click(q(panel, 'document-window-adopt-merge'))
    expect(q(panel, 'document-window-conflict')).toBeNull()
    await click(q(panel, 'document-window-save'))
    expect(store.cards.calls).toHaveLength(2)
    expect(store.cards.calls[1]!.idempotencyKey).not.toBe(store.cards.calls[0]!.idempotencyKey)
  })

  // A document no card holds is edited by its doc_id; the server's read decides (edit_path).
  it('without card coordinates a standalone document (edit_path=non_card) is edited and saved by its own id, never through a card', async () => {
    store.cards.editPaths.set(REPORT, 'non_card')
    const before = store.cards.revisions.get(REPORT) ?? 0
    openDocumentWindow(REPORT, 'edit')
    await waitUntil(() => panels()[0])
    await settle(3)
    const panel = panels()[0]!
    const area = q(panel, 'document-window-textarea') as HTMLTextAreaElement
    await waitUntil(() => expect(area.value).toBe('# 결과\n\n본문입니다.\n'))
    await type(area, '# 결과\n\n독립 문서 수정.\n')
    await click(q(panel, 'document-window-save'))
    expect(store.saves()).toEqual([[REPORT, `${FRONT}\n# 결과\n\n독립 문서 수정.\n`]])
    expect(store.cards.standaloneCalls).toHaveLength(1)
    expect(store.cards.standaloneCalls[0]).toMatchObject({ docId: REPORT, expectedDocId: REPORT, expectedRevision: before })
    expect(store.cards.revisions.get(REPORT)).toBe(before + 1)
    expect(String(store.cards.standaloneCalls[0]!.idempotencyKey)).toMatch(/^[0-9a-f-]{36}$/)
    expect(store.cards.calls).toHaveLength(0)
    // A confirmed N+1 without a card line is a success: back to the view with the saved text.
    expect(windows()).toEqual([[REPORT, 'view']])
    await waitUntil(() => expect(q(panel, 'md-viewer-content')!.textContent).toContain('독립 문서 수정.'))
  })

  it('a document a card holds (edit_path=card) opened without its coordinates stays blocked: nothing is saved', async () => {
    store.cards.editPaths.set(REPORT, 'card')
    openDocumentWindow(REPORT, 'edit')
    await waitUntil(() => panels()[0])
    await settle(3)
    const panel = panels()[0]!
    await waitUntil(() => expect(q(panel, 'document-window-editor-error')!.textContent).toContain('카드 연결이 없어 편집할 수 없습니다'))
    expect(q(panel, 'document-window-textarea')).toBeNull()
    expect(q(panel, 'document-window-save')!.hasAttribute('disabled')).toBe(true)
    expect(store.saves()).toEqual([])
    expect(store.cards.calls).toHaveLength(0)
    expect(store.cards.standaloneCalls).toHaveLength(0)
  })

  it('opening with ✎ while the view is open turns that window to the editor', async () => {
    const panel = await open(REPORT)
    openDocumentWindow(REPORT, 'edit', { card: cardContext(REPORT) })
    await settle(3)
    expect(panels()).toHaveLength(1)
    expect(q(panel, 'document-window-textarea')).not.toBeNull()
  })
})

/** A /api/v2 error answer: `{ ok: false, error: { code, params } }`. */
function v2Error(status: number, code: string, params: Record<string, unknown> = {}) {
  return { isAxiosError: true, response: { status, data: { ok: false, error: { code, params } } } }
}
