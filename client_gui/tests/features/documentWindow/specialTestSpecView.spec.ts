// A test scenario in the document window, as the App Shell mounts it (DocumentWindows): the scenario's Cases with result,
// category, execution mode and required marks; a live run marks its Cases pending and shows its progress; ✎ edits the stored
// text and Save writes it with its frontmatter and the view reads it again; a legacy, failed or not-yet-written scenario keeps
// the Markdown body, and turns into its scenario view once the server answers it as one; other types stay on the MD Viewer.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, openDocumentWindow } from '@/features/documentWindow'
import { DOCUMENT_WINDOW_POLL_MS, DOCUMENT_WINDOW_REFRESH_COALESCE_MS } from '@/features/documentWindow/useDocumentWindowEvents'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake, type Reply, type RouteHandle } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import {
  EMPTY_SPEC,
  FRONT,
  LEGACY,
  ORDER,
  RECORDS,
  SPEC,
  specAnswer,
} from '@testkit/seed/features/documentWindow/specialDocumentWindowFixtures'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const TEST_READ = 'GET /api/v1/documents/:doc/test-document'
const PLAN_READ = 'GET /api/v1/documents/:doc/work-plan'

/** The test-document answer per document: a function, so a test can change what the server says next. */
const answers = new Map<string, () => Reply>()
let store: DocumentWindowStore
let specRoute: RouteHandle
let planRoute: RouteHandle
let clock: FakeClock | null = null

beforeEach(async () => {
  closeAllDocumentWindows()
  setCurrentUser({ username: 'worker', email: null, isAdmin: false })
  store = documentWindowStore()
  for (const [id, fields] of Object.entries(RECORDS)) store.record(id, fields)
  store.files.set(SPEC, `${FRONT}\n# 로그인 시나리오\n`)
  store.files.set(LEGACY, `${FRONT}\n# 옛 형식\n\n실행 명령 목록\n`)
  store.files.set(ORDER, '# 지시\n')
  answers.clear()
  answers.set(SPEC, () => apiFake.ok(specAnswer()))
  answers.set(LEGACY, () => apiFake.ok({ ok: true, kind: 'TS', doc_id: LEGACY, contract_version: 1 }))
  answers.set(EMPTY_SPEC, () => apiFake.ok({ ok: true, kind: 'TS', doc_id: EMPTY_SPEC, contract_version: null, can_start_spec: true }))
  specRoute = apiFake.on(TEST_READ, (request) => {
    const reply = answers.get(request.path.split('/')[4] ?? '')
    return reply ? reply() : httpError(404)
  })
  planRoute = apiFake.on(PLAN_READ, () => httpError(404))
  await mountApp(DocumentWindows, { locale: 'ko' })
})

afterEach(() => {
  clock?.restore()
  clock = null
  closeAllDocumentWindows()
  setCurrentUser(null)
  document.body.querySelectorAll('.ui-modal-overlay').forEach((node) => node.remove())
})

// --- DOM helpers (the windows are teleported to <body>) ---------------------------------------------------

function panelOf(docId: string): HTMLElement {
  const panel = [...document.body.querySelectorAll<HTMLElement>('.ui-modeless-panel')].find((node) =>
    node.querySelector(`[data-test="document-window"][data-doc="${docId}"]`),
  )
  if (!panel) throw new Error(`no window for ${docId}`)
  return panel
}
const q = (root: ParentNode, id: string) => root.querySelector<HTMLElement>(`[data-test="${id}"]`)
const qa = (root: ParentNode, id: string) => [...root.querySelectorAll<HTMLElement>(`[data-test="${id}"]`)]
const text = (node: Element | null) => (node?.textContent ?? '').replace(/\s+/g, ' ').trim()
async function click(node: HTMLElement | null) {
  if (!node) throw new Error('nothing to click')
  node.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await settle(3)
}
async function type(node: HTMLElement | null, value: string) {
  const area = node as HTMLTextAreaElement
  area.value = value
  area.dispatchEvent(new Event('input', { bubbles: true }))
  await settle(3)
}
async function open(docId: string, mode: 'view' | 'edit' = 'view'): Promise<HTMLElement> {
  openDocumentWindow(docId, mode, { card: cardContext(docId) })
  await waitUntil(() => panelOf(docId))
  await settle(3)
  return panelOf(docId)
}
/** Document type codes the operator never sees (TS, TSR, TR, T, D, … next to text or alone). */
const TYPE_CODE = /(^|[^A-Za-z0-9])(WP|TSC|TSR|TS|TR2|TR|NR|DS|DB|T2|D|L|P|N|T|R)(?=$|[^A-Za-z0-9])/
/** What the panel shows as text plus every tooltip and label in it. */
function shown(panel: HTMLElement): string {
  const titles = [...panel.querySelectorAll<HTMLElement>('[title]')].map((node) => node.getAttribute('title'))
  const labels = [...panel.querySelectorAll<HTMLElement>('[aria-label]')].map((node) => node.getAttribute('aria-label'))
  return [panel.textContent ?? '', ...titles, ...labels].join('\n')
}

describe('test scenario in the document window', () => {
  it('a specification scenario shows its Cases with result, category, mode and required marks', async () => {
    const panel = await open(SPEC)
    expect(q(panel, 'document-window-body')!.getAttribute('data-view')).toBe('test')
    expect(q(panel, 'test-spec-panel')).not.toBeNull()
    expect(q(panel, 'md-viewer')).toBeNull()

    expect(text(q(panel, 'test-spec-count'))).toBe('케이스 2개')
    expect(text(q(panel, 'test-spec-summary'))).toContain('필수 1개')
    const overall = q(panel, 'test-spec-overall')!
    expect(overall.getAttribute('data-tone')).toBe('danger')
    expect(overall.getAttribute('title')).toBe('종합 결과: 실패')
    // A result the live source moved past is a mark, not a band of text.
    const stale = [...panel.querySelectorAll('[data-key="test.stale"]')]
    expect(stale).toHaveLength(1)
    expect(stale[0].getAttribute('title')).toBe('지금 소스와 다른 결과입니다')
    expect(stale[0].textContent).toBe('!')
    expect(text(q(panel, 'test-spec-intro'))).toBe('로그인 화면을 확인한다.')

    const cases = qa(panel, 'test-spec-case')
    expect(cases.map((node) => node.getAttribute('data-case-id'))).toEqual(['C-1', 'C-2'])
    expect(qa(panel, 'test-spec-case-verdict').map((node) => [node.textContent, node.getAttribute('title')])).toEqual([
      ['✓', '통과'],
      ['✕', '실패'],
    ])
    const marks = (node: HTMLElement) => qa(node, 'test-mark').map((mark) => mark.getAttribute('title'))
    expect(marks(cases[0])).toEqual(['자동 실행', '필수'])
    expect(marks(cases[1])).toEqual(['사람이 확인', '선택'])
    expect(text(cases[0].querySelector('.ts-chip'))).toBe('정상')
    // The written fields, blank ones left out, in the v0.1 order.
    expect([...cases[0].querySelectorAll('dt')].map((node) => node.textContent)).toEqual(['절차', '기대 결과'])
    expect([...cases[0].querySelectorAll('dd')].map((node) => node.textContent)).toEqual(['1. 로그인', '대시보드'])
    expect(shown(panel)).not.toMatch(TYPE_CODE)
  })

  it('a live run marks its Cases pending and shows its progress', async () => {
    answers.set(
      SPEC,
      () =>
        apiFake.ok(
          specAnswer({
            active_run: { run_id: 'run-2', status: 'running', case_total: 2 },
            pending_case_ids: ['C-2'],
            progress: { automated_total: 2, automated_completed: 1 },
          }),
        ),
    )
    const panel = await open(SPEC)
    await waitUntil(() => expect(qa(panel, 'test-spec-case-pending').map((node) => node.getAttribute('title'))).toEqual(['결과 기다리는 중']))
    const running = panel.querySelector('[data-key="test.running"]')!
    expect(running.textContent).toBe('⋯1/2')
    expect(running.getAttribute('title')).toBe('실행 중 1/2')
    // The previous verdict is not shown as this run's.
    expect(q(panel, 'test-spec-overall')).toBeNull()
  })

  it('✎ edits the stored text of a test document; Save writes it with the frontmatter and the view reads it again', async () => {
    const panel = await open(SPEC)
    await click(q(panel, 'document-window-edit'))
    const area = q(panel, 'document-window-textarea') as HTMLTextAreaElement
    expect(area.value).toBe('# 로그인 시나리오\n')
    answers.set(SPEC, () => apiFake.ok(specAnswer({ intro: '바뀐 소개' })))
    await type(area, '# 로그인 시나리오\n\n바뀐 소개\n')
    await click(q(panel, 'document-window-save'))
    expect(store.saves()).toEqual([[SPEC, `${FRONT}\n# 로그인 시나리오\n\n바뀐 소개\n`]])
    await waitUntil(() => expect(text(q(panel, 'test-spec-intro'))).toBe('바뀐 소개'))
    expect(specRoute.requests).toHaveLength(2)
  })

  it('a legacy test document keeps the Markdown body', async () => {
    const panel = await open(LEGACY)
    await waitUntil(() => expect(q(panel, 'test-document-body')!.getAttribute('data-state')).toBe('fallback'))
    expect(q(panel, 'test-spec-panel')).toBeNull()
    expect(q(panel, 'md-viewer-content')!.querySelector('h1')!.textContent).toBe('옛 형식')
  })

  it('a failed read keeps the Markdown body too (fail open, as v0.1)', async () => {
    answers.set(SPEC, () => httpError(500))
    const panel = await open(SPEC)
    await waitUntil(() => expect(q(panel, 'test-document-body')!.getAttribute('data-state')).toBe('fallback'))
    expect(q(panel, 'md-viewer-content')!.querySelector('h1')!.textContent).toBe('로그인 시나리오')
  })

  it('a scenario before it is written opens empty, and becomes its scenario view once the server has one', async () => {
    clock = fakeClock()
    const panel = await open(EMPTY_SPEC)
    await waitUntil(() => expect(q(panel, 'test-document-body')!.getAttribute('data-state')).toBe('fallback'))
    expect(text(q(panel, 'md-viewer'))).toBe('')

    store.files.set(EMPTY_SPEC, `${FRONT}\n# 시나리오\n`)
    answers.set(EMPTY_SPEC, () => apiFake.ok({ ...specAnswer(), doc_id: EMPTY_SPEC }))
    await clock.advance(DOCUMENT_WINDOW_POLL_MS + DOCUMENT_WINDOW_REFRESH_COALESCE_MS + 200)
    await settle(3)

    await waitUntil(() => expect(q(panel, 'test-document-body')!.getAttribute('data-state')).toBe('structured'))
    expect(qa(panel, 'test-spec-case')).toHaveLength(2)
  })

  it('a document of another type stays on the MD Viewer', async () => {
    const panel = await open(ORDER)
    expect(q(panel, 'document-window-body')!.getAttribute('data-view')).toBe('markdown')
    expect(planRoute.requests).toHaveLength(0)
    expect(specRoute.requests).toHaveLength(0)
  })
})
