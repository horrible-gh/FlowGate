// The document window's footer follows the body state: a report before its run opens as an empty document, an unreadable
// body offers [복구] when the diagnosis says it is recoverable and [본문 다시 입력] otherwise, a person who may not edit gets
// [Close] only, and an exact window (the 「Document before conversion」 link) shows that very id read only, without the chain.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import i18n from '@shared/i18n'
import { DocumentWindows, closeAllDocumentWindows, documentWindowList, openDocumentWindow } from '@/features/documentWindow'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const REPORT = 'flowgate.v02.0053.0007-TR'
const EMPTY_REPORT = 'flowgate.v02.0053.0009-TR'
const GROUP = 'flowgate.v02.0053'
/** a document whose body cannot be read (file not found), and one the person may not edit. */
const UNREADABLE = 'flowgate.v02.0053.0010-R'
const LOCKED = 'flowgate.v02.0053.0011-R'
const DIAGNOSIS = 'GET /api/v1/documents/body-diagnosis'
const RECOVER = 'POST /api/v1/documents/:doc/regenerate'

let store: DocumentWindowStore
let diagnosis: RouteHandle
let recover: RouteHandle

/** A recovery diagnosis as the server sends it, with one item per document. */
function diagnosedAs(items: Array<{ docId: string; method: string; recoverable: boolean }>) {
  return {
    ok: true,
    scope: { kind: 'group', id: GROUP, project_id: 'flowgate' },
    storage_root: {
      effective: 'D:/flowgate/storage',
      source: 'project_setting',
      configured: { env: null, project: null, system: null, default: 'C:/s' },
    },
    summary: { checked: items.length, unreadable: items.length, recoverable: items.filter((i) => i.recoverable).length, storage_root_suspect: 0, suspect_roots: [] },
    items: items.map((i) => ({
      doc_id: i.docId,
      code: '0010-R',
      title: '요구사항',
      type: 'R',
      status: 'draft',
      file_path: 'documents/flowgate/main/v02/0053/0010-R_requirement.md',
      reason: 'file_not_found',
      method: i.method,
      recoverable: i.recoverable,
      body_loss: i.recoverable ? 'possible' : null,
      origin: { card: false },
      candidate: null,
      evidence: null,
    })),
    fingerprint: 'f'.repeat(64),
  }
}

/** Answers the diagnosis read with `items` from now on; the handle counts the reads made after this call. */
function diagnoses(items: Array<{ docId: string; method: string; recoverable: boolean }>): void {
  diagnosis = apiFake.on(DIAGNOSIS, apiFake.ok(diagnosedAs(items)))
}

beforeEach(async () => {
  closeAllDocumentWindows()
  setCurrentUser({ username: 'worker', email: null, isAdmin: false })
  store = documentWindowStore()
  store.files.set(REPORT, '---\ntitle: 작업레포트 — T#2\n---\n# 결과\n\n본문입니다.\n')
  store.files.set(UNREADABLE, '# 옛 본문\n')
  store.files.set(LOCKED, '# 잠김\n')
  store.record(REPORT, { title: '작업레포트 — T#2', status: 'open', doc_review_status: 'pending_review' })
  store.record(EMPTY_REPORT, { title: '레포트', status: 'draft', doc_review_status: null })
  store.record(UNREADABLE, { type_code: 'R', title: '요구사항', status: 'draft', doc_review_status: null })
  store.record(LOCKED, { type_code: 'R', title: '잠긴 요구사항', status: 'draft', doc_review_status: null, is_editable: false })
  diagnosis = apiFake.on(DIAGNOSIS, apiFake.ok(diagnosedAs([])))
  recover = apiFake.on(RECOVER, apiFake.ok({ method: 'regenerate_stub', body_loss: 'none', body_lost: false }))
  await mountApp(DocumentWindows, {})
})

afterEach(() => {
  closeAllDocumentWindows()
  setCurrentUser(null)
  document.body.querySelectorAll('.ui-modal-overlay').forEach((node) => node.remove())
})

// --- DOM helpers (the windows are teleported to <body>) -----------------------------------------------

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

/** The footer settles once the body state is known: wait for the expected buttons. */
async function expectFooter(panel: HTMLElement, expected: Array<string | null>): Promise<void> {
  await waitUntil(() => expect(footer(panel)).toEqual(expected))
}

describe('a report before its run opens as an empty document', () => {
  it('opens as an empty document in the view; a file not written yet is not a readable body, so the editor is blocked and nothing is sent', async () => {
    const panel = await open(EMPTY_REPORT)
    await waitUntil(() => expect(q(panel, 'md-viewer-content')!.textContent).toBe(''))
    expect(q(panel, 'document-window-body')!.textContent!.trim()).toBe('')
    await expectFooter(panel, ['document-window-edit', 'document-window-close'])
    expect(q(panel, 'document-window-dot')!.getAttribute('data-tone')).toBe('neutral')
    await click(q(panel, 'document-window-edit'))
    expect(q(panel, 'document-window-textarea')).toBeNull()
    await waitUntil(() => expect(q(panel, 'document-window-editor-error')!.textContent).toContain('본문을 읽을 수 없어 편집할 수 없습니다'))
    expect(q(panel, 'document-window-save')!.hasAttribute('disabled')).toBe(true)
    expect(store.saves()).toEqual([])
  })

  it('✎ as the entry point on the empty report shows the blocked editor, never an empty string to save', async () => {
    const panel = await open(EMPTY_REPORT, 'edit')
    await waitUntil(() => expect(q(panel, 'document-window-save')!.hasAttribute('disabled')).toBe(true))
    expect(q(panel, 'document-window-textarea')).toBeNull()
  })
})

// The body shows a short state block only; the footer at the bottom right is the one action group, by state: unreadable
// with a recoverable diagnosis [복구] [본문 다시 입력] [닫기] and no [편집]; readable or empty [편집] [닫기]; not editable
// [닫기]; editing: the editor bar. [복구] runs only on its click.
describe('the view footer follows the body state', () => {
  it('readable: [Edit] [Close]; a person who may not edit gets [Close] only', async () => {
    await expectFooter(await open(REPORT), ['document-window-edit', 'document-window-close'])
    await expectFooter(await open(LOCKED), ['document-window-close'])
    setCurrentUser(null)
    closeAllDocumentWindows()
    await expectFooter(await open(REPORT), ['document-window-close'])
  })

  it('an empty document: the empty view with [Edit] only when allowed, no diagnosis', async () => {
    const panel = await open(EMPTY_REPORT)
    await expectFooter(panel, ['document-window-edit', 'document-window-close'])
    expect(q(panel, 'document-window-body')!.textContent!.trim()).toBe('')
    expect(diagnosis.requests).toHaveLength(0)
  })

  it('unreadable, diagnosed recoverable: [Restore] [Re-enter body] [Close], no [Edit], no button in the body; Restore only on click', async () => {
    store.unreadable.add(UNREADABLE)
    diagnoses([{ docId: UNREADABLE, method: 'regenerate_stub', recoverable: true }])
    const panel = await open(UNREADABLE)
    await expectFooter(panel, ['document-window-recover', 'document-window-reenter', 'document-window-close'])
    expect([...q(panel, 'document-window-viewer-bar')!.querySelectorAll('button')].map((b) => b.textContent!.trim())).toEqual([
      '복구',
      '본문 다시 입력',
      '닫기',
    ])
    expect(q(panel, 'md-viewer-unreadable')!.querySelectorAll('button')).toHaveLength(0)
    expect(q(panel, 'md-viewer-unreadable')!.textContent).toContain('파일 없음 · AI도 이 문서를 읽지 못합니다.')
    expect(diagnosis.requests[0]!.query).toEqual({ group_id: GROUP })
    expect(recover.requests).toHaveLength(0)

    store.unreadable.delete(UNREADABLE)
    store.files.set(UNREADABLE, '# 복구됨\n')
    await click(q(panel, 'document-window-recover'))
    expect(recover.requests).toHaveLength(1)
    expect(recover.requests[0]!.path).toBe(`/api/v1/documents/${UNREADABLE}/regenerate`)
    expect(recover.requests[0]!.body).toEqual({ expected_method: 'regenerate_stub' })
    await waitUntil(() => expect(q(panel, 'md-viewer-content')!.querySelector('h1')!.textContent).toBe('복구됨'))
    expect(q(panel, 'md-viewer-recover-notice')!.textContent).toBe('본문을 복구했습니다.')
    await expectFooter(panel, ['document-window-edit', 'document-window-close'])
  })

  it('unreadable, not recoverable: the guide line and [Re-enter body] [Close]; it opens the editor (Cancel · Save · Close)', async () => {
    store.unreadable.add(UNREADABLE)
    diagnoses([{ docId: UNREADABLE, method: 'read_error_manual', recoverable: false }])
    const panel = await open(UNREADABLE)
    await expectFooter(panel, ['document-window-reenter', 'document-window-close'])
    expect(q(panel, 'md-viewer-recover-guide')!.textContent).toBe(i18n.global.t('gui.document.recover.guide.read_error_manual'))
    await click(q(panel, 'document-window-reenter'))
    expect(windows()).toEqual([[UNREADABLE, 'edit']])
    expect(q(panel, 'document-window-viewer-bar')).toBeNull()
    expect([...q(panel, 'document-window-close')!.parentElement!.querySelectorAll('button')].map((b) => b.getAttribute('data-test'))).toEqual([
      'document-window-cancel',
      'document-window-save',
      'document-window-close',
    ])
  })

  it('unreadable when no diagnosis answers: [Re-enter body] [Close]', async () => {
    store.unreadable.add(UNREADABLE)
    diagnosis = apiFake.on(DIAGNOSIS, httpError(500, { detail: 'x' }))
    await expectFooter(await open(UNREADABLE), ['document-window-reenter', 'document-window-close'])
  })

  it('unreadable without the right to edit: [Close] only, and no diagnosis is read', async () => {
    store.unreadable.add(LOCKED)
    const panel = await open(LOCKED)
    await waitUntil(() => expect(q(panel, 'md-viewer-unreadable')).not.toBeNull())
    await expectFooter(panel, ['document-window-close'])
    expect(diagnosis.requests).toHaveLength(0)
  })

  it('a failed read: the body keeps its retry and the footer has [Close] only', async () => {
    store.failing.add(REPORT)
    const panel = await open(REPORT)
    await waitUntil(() => expect(q(panel, 'md-viewer-retry')).not.toBeNull())
    await expectFooter(panel, ['document-window-close'])
    store.failing.delete(REPORT)
    await click(q(panel, 'md-viewer-retry'))
    await expectFooter(panel, ['document-window-edit', 'document-window-close'])
  })
})

describe('the exact window shows that very id, read only', () => {
  const OLD = 'flowgate.v02.0053.0012-R'
  const NEW = 'flowgate.v02.0053.0013-B'
  const Part = defineComponent({ props: { docId: String }, setup: (props) => () => h('span', { 'data-test': 'aside-part' }, props.docId) })

  beforeEach(() => {
    store.record(OLD, { type_code: 'R', title: '옛 요구사항', status: 'draft', doc_review_status: null, superseded_by: NEW })
    store.record(NEW, { type_code: 'B', title: '버그', status: 'draft', doc_review_status: null })
    store.files.set(OLD, '# 옛 본문\n')
    store.files.set(NEW, '# 새 본문\n')
  })

  const exactPanel = (): HTMLElement => {
    const panel = panels().find((node) => node.querySelector('[data-test="document-window"][data-exact="true"]'))
    if (!panel) throw new Error('no exact window')
    return panel
  }
  async function openExact(docId: string, aside = true): Promise<HTMLElement> {
    openDocumentWindow(docId, 'view', { exact: true, aside: aside ? { component: Part, props: { docId } } : null })
    await waitUntil(() => exactPanel())
    await settle(3)
    return exactPanel()
  }

  it('a usual open still follows superseded_by to the new document', async () => {
    openDocumentWindow(OLD)
    await waitUntil(() => expect(q(panelOf(OLD), 'document-window')!.getAttribute('data-shown')).toBe(NEW))
    const panel = panelOf(OLD)
    expect(q(panel, 'document-window-title')!.textContent).toBe('버그')
    expect(q(panel, 'document-window-aside')).toBeNull()
  })

  it("shows that very id read only: its title and body, [Close] alone, its opener's part; the chain is not read", async () => {
    const panel = await openExact(OLD)
    await waitUntil(() => expect(q(panel, 'md-viewer-content')!.querySelector('h1')!.textContent).toBe('옛 본문'))
    expect(q(panel, 'document-window')!.getAttribute('data-shown')).toBe(OLD)
    expect(q(panel, 'document-window-title')!.textContent).toBe('옛 요구사항')
    expect(footer(panel)).toEqual(['document-window-close'])
    expect(store.recordReads(OLD)).toBe(1)
    expect(store.recordReads(NEW)).toBe(0)
    expect(store.contentReads(NEW)).toBe(0)
    expect(q(panel, 'document-window-aside')!.textContent).toBe(OLD)
    expect(windows()).toEqual([[OLD, 'view']])
    await click(q(panel, 'document-window-close'))
    expect(windows()).toEqual([])
  })

  it('an unreadable old body offers no Restore or Re-enter body and reads no diagnosis', async () => {
    store.unreadable.add(OLD)
    diagnoses([{ docId: OLD, method: 'regenerate_stub', recoverable: true }])
    const panel = await openExact(OLD, false)
    await waitUntil(() => expect(q(panel, 'md-viewer-unreadable')).not.toBeNull())
    expect(footer(panel)).toEqual(['document-window-close'])
    expect(diagnosis.requests).toHaveLength(0)
  })

  it('the exact and the usual window of one id stand side by side', async () => {
    await openExact(OLD)
    openDocumentWindow(OLD)
    await settle(3)
    expect(panels()).toHaveLength(2)
    expect(documentWindowList().map((win) => [win.id, win.shown])).toEqual([
      [`exact:${OLD}`, OLD],
      [OLD, NEW],
    ])
  })
})
