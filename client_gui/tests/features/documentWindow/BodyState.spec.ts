// A body that cannot be read is reported the same way everywhere (the line, the Designer's card head, the viewer and the
// window's footer) and is never edited into an empty string.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { documentContentRead, toDocumentRecord } from '@/features/document/api/document'
import { documentErrorOf } from '@/features/document/documentError'
import { cardLineUnreadableBodyStates as UNREADABLE_BODY_STATES, cardLineWarns as lineWarns, toCardLineRecord } from '@/features/document/api/cardLine'
import { toCardDocument } from '@/features/project/flowCanvasApi'
import { changedFlowOf } from '@/features/project/flowCanvasEvents'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { lineWarns as centerLineWarns, UNREADABLE_BODY_STATES as CENTER_STATES, type FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { lineWarns as partsLineWarns, slotLineCard, UNREADABLE_BODY_STATES as PARTS_STATES } from '@/features/designer/inspector/parts/slotStateView'
import InspectorSlotRow from '@/features/designer/inspector/parts/InspectorSlotRow.vue'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import MdViewer from '@/features/documentWindow/MdViewer.vue'
import { DocumentWindows, closeAllDocumentWindows, openDocumentWindow } from '@/features/documentWindow'
import { setCurrentUser } from '@/core/auth/currentUser'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { exposed } from '@testkit/mount/exposed'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { cardContext, cardDocumentReplies } from '@testkit/seed/features/documentWindow/cardDocumentReplies'

const DOC = 'flowgate.v02.0064.0001-R'
const CONTENT = 'GET /api/v1/documents/content'
const DOCUMENT = 'GET /api/v1/documents/:doc'

interface ViewerExposed {
  status: { state: string; recoverable: boolean; recovering: boolean }
  loadContent: () => Promise<boolean>
}

const el = (wrapper: VueWrapper, id: string) => wrapper.find(`[data-test="${id}"]`)
const inBody = (id: string) => document.body.querySelector<HTMLElement>(`[data-test="${id}"]`)

function click(node: HTMLElement | null): void {
  if (!node) throw new Error('nothing to click')
  node.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

beforeEach(() => {
  setCurrentUser(null)
  closeAllDocumentWindows()
})

afterEach(() => {
  closeAllDocumentWindows()
  setCurrentUser(null)
})

describe('an unreadable body has one set of states and one reading of a 404', () => {
  it.each(['file_path_missing', 'file_not_found', 'path_unresolved'] as const)('404 %s is unreadable, not a blank document', async (reason) => {
    apiFake.on(CONTENT, httpError(404, { detail: 'unchanged', reason }))
    expect(await documentContentRead(DOC)).toEqual({ docId: DOC, content: '', missing: true, state: 'unreadable', reason })
  })

  it('keeps old 404 behavior and throws other errors', async () => {
    apiFake.on(CONTENT, httpError(404, { detail: 'missing' }))
    expect(await documentContentRead(DOC)).toEqual({ docId: DOC, content: '', missing: true })
    for (const status of [403, 500]) {
      apiFake.on(CONTENT, httpError(status, { reason: 'file_not_found' }))
      const error = await documentContentRead(DOC).then(
        () => null,
        (caught: unknown) => caught,
      )
      expect(error).not.toBeNull()
      expect(documentErrorOf(error).status).toBe(status)
    }
  })

  it.each(['readable', 'file_path_missing', 'file_not_found', 'path_unresolved', 'read_error', null, undefined, 'future_state'])(
    'preserves %s and uses the same warning for the row and card head',
    async (state) => {
      const raw = {
        slot: 'requirement',
        doc_type: 'R',
        doc_id: state === null ? null : DOC,
        has_body: false,
        ...(state !== undefined ? { body_state: state } : {}),
      }
      const line = toCardDocument(raw)
      const written = toCardLineRecord(raw)!
      expect(line.bodyState).toBe(state)
      expect(written.bodyState).toBe(state)
      expect(Object.hasOwn(line, 'bodyState')).toBe(state !== undefined)
      expect(Object.hasOwn(written, 'bodyState')).toBe(state !== undefined)
      const warns = typeof state === 'string' && UNREADABLE_BODY_STATES.has(state)
      expect(lineWarns(line)).toBe(warns)
      expect(centerLineWarns(line)).toBe(warns) // the Designer's own copies of the rule
      expect(partsLineWarns(line)).toBe(warns)
      const row = slotLineCard({ id: line.docId }, line, { changeable: true, running: () => false })
      const { wrapper: rowView } = await mountApp(InspectorSlotRow, {
        props: { name: '요구사항', id: line.docId, bodyState: row.bodyState },
      })
      expect(el(rowView as unknown as VueWrapper, 'inspector-slot-unreadable').exists()).toBe(warns)
      const graph = { nodes: [{ id: 'n', kind: 'requirement', title: 'R', x: 0, y: 0, cardDocuments: [line] }], edges: [] } as unknown as FlowGraph
      const data = toVueFlowNodes(graph, null)[0]!.data!
      expect(data.bodyUnreadable === true).toBe(warns)
      const { wrapper: head } = await mountApp(FlowNodeCard, { props: { id: 'n', data }, stubs: { Handle: true } })
      expect(el(head as unknown as VueWrapper, 'designer-canvas-node-body-warning').exists()).toBe(warns)
      if (warns) expect(row.blank).toBe(false)
    },
  )

  it('never warns for a documentless line, including a stale state', () => {
    for (const warns of [lineWarns, centerLineWarns, partsLineWarns]) {
      expect(warns({ docId: null, bodyState: 'read_error' })).toBe(false)
    }
  })

  it('keeps one set of unreadable states in features/document, the Designer Center and the Inspector parts', () => {
    // The Designer Center and the Inspector parts may not import features/document (structure 0024 / 0026 / 0048).
    expect([...CENTER_STATES].sort()).toEqual([...UNREADABLE_BODY_STATES].sort())
    expect([...PARTS_STATES].sort()).toEqual([...UNREADABLE_BODY_STATES].sort())
  })

  it.each(['documents', 'future_reason'])('refreshes Canvas for the %s reason', (reason) => {
    expect(changedFlowOf(JSON.stringify({ payload: { flow_id: 'flow', reason, origin_client_id: null } }))).toBe('flow')
  })
})

describe('the unreadable viewer shows the reason and no buttons', () => {
  it.each(['ko', 'en', 'ja'] as const)('shows the reason and AI warning in %s on one line; the viewer itself has no buttons', async (locale) => {
    apiFake.on(CONTENT, httpError(404, { reason: 'file_path_missing' }))
    // No recovery method can be offered while the diagnosis itself is unavailable.
    apiFake.on('GET /api/v1/documents/body-diagnosis', httpError(500, { detail: 'diagnosis unavailable' }))
    const { wrapper } = await mountApp(MdViewer, { props: { docId: DOC }, locale })
    const w = wrapper as unknown as VueWrapper
    await waitUntil(() => expect(el(w, 'md-viewer-unreadable').exists()).toBe(true))
    expect(el(w, 'md-viewer-unreadable').text()).toContain(i18n.global.t('gui.document.bodyState.aiUnreadable'))
    expect(w.text()).not.toContain('gui.document.bodyState')
    expect(el(w, 'md-viewer-content').exists()).toBe(false)
    expect(el(w, 'md-viewer-unreadable').find('.md-viewer__state-message').text()).toBe(
      `${i18n.global.t('gui.document.bodyState.file_path_missing')} · ${i18n.global.t('gui.document.bodyState.aiUnreadable')}`,
    )
    // The viewer reports the state; the window footer's [본문 다시 입력] belongs to the window.
    expect(exposed<ViewerExposed>(w).status).toEqual({ state: 'unreadable', recoverable: false, recovering: false })
    await w.setProps({ canReenter: true })
    await settle(3)
    expect(w.findAll('button')).toHaveLength(0)
  })

  it('keeps a frontmatter-only document empty and clears the warning after a successful reload', async () => {
    apiFake.on(CONTENT, httpError(404, { reason: 'file_not_found' }), apiFake.ok({ content: '---\ntitle: Empty\n---\n' }))
    const { wrapper } = await mountApp(MdViewer, { props: { docId: DOC } })
    const w = wrapper as unknown as VueWrapper
    await waitUntil(() => expect(el(w, 'md-viewer-unreadable').exists()).toBe(true))
    await exposed<ViewerExposed>(w).loadContent()
    await settle(3)
    expect(el(w, 'md-viewer-unreadable').exists()).toBe(false)
    expect(el(w, 'md-viewer-content').text()).toBe('')
  })

  it('reads the server editability without inventing permission from a missing field', () => {
    expect(toDocumentRecord({ doc_id: DOC }).isEditable).toBeUndefined()
    expect(toDocumentRecord({ doc_id: DOC, is_editable: false }).isEditable).toBe(false)
  })
})

describe('the document window keeps an unreadable body out of the editor', () => {
  it('an unreadable body is never edited into an empty string; the editor is blocked and nothing is sent', async () => {
    setCurrentUser({ username: 'worker', email: null, isAdmin: false })
    // The card read answers the stored state of the file; the standalone and content reads answer the same missing file.
    const cards = cardDocumentReplies(
      () => ({ missing: true, reason: 'file_path_missing' }),
      async () => undefined,
    )
    apiFake.on(DOCUMENT, apiFake.ok({ doc_id: DOC, type_code: 'R', title: 'R', status: 'draft', is_editable: true }))
    apiFake.on(CONTENT, httpError(404, { reason: 'file_path_missing' }))
    await mountApp(DocumentWindows, {})
    openDocumentWindow(DOC, 'view', { card: cardContext(DOC) })
    await waitUntil(() => expect(inBody('document-window-viewer-bar')).not.toBeNull())
    // The window is teleported to <body> (ModelessShell), so it is read from the document, not the wrapper.
    // The footer offers [본문 다시 입력] in place of [편집], beside [닫기].
    await waitUntil(() =>
      expect([...inBody('document-window-viewer-bar')!.querySelectorAll('button')].map((b) => b.getAttribute('data-test')))
        .toEqual(['document-window-reenter', 'document-window-close']),
    )
    click(inBody('document-window-reenter'))
    await settle(3)
    expect(inBody('document-window-textarea')).toBeNull()
    expect(inBody('document-window-editor-error')!.textContent).toContain('본문을 읽을 수 없어 편집할 수 없습니다')
    expect(apiFake.requests.filter((request) => request.method !== 'GET')).toEqual([])
    expect(cards.calls).toEqual([])
    expect(cards.standaloneCalls).toEqual([])
  })
})
