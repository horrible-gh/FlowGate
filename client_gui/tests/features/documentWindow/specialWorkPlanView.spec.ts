// A work plan in the document window, as the App Shell mounts it (DocumentWindows): the plan table (read only, the quantity
// boxes and one row per Step), ✎ edits the stored plan text in the same window and Save writes it and reads the table again;
// a plan the server cannot read as a table shows one short line and its raw text; any other failed read hands the document
// to the MD Viewer.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { DocumentWindows, closeAllDocumentWindows, openDocumentWindow } from '@/features/documentWindow'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { documentWindowStore, type DocumentWindowStore } from '@testkit/seed/features/documentWindow/documentWindowStore'
import { PLAN, RECORDS, FRONT, planAnswer, planBody } from '@testkit/seed/features/documentWindow/specialDocumentWindowFixtures'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const PLAN_READ = 'GET /api/v1/documents/:doc/work-plan'

/** The plan read's reply; a test replaces `reply` to say what the server answers. */
const plan = { reply: (): Reply => apiFake.ok(planAnswer(planBody())) }
let store: DocumentWindowStore
let planRoute: { requests: unknown[] }

beforeEach(async () => {
  closeAllDocumentWindows()
  setCurrentUser({ username: 'worker', email: null, isAdmin: false })
  store = documentWindowStore()
  for (const [id, fields] of Object.entries(RECORDS)) store.record(id, fields)
  store.files.set(PLAN, JSON.stringify(planBody(), null, 2))
  plan.reply = () => apiFake.ok(planAnswer(planBody()))
  planRoute = apiFake.on(PLAN_READ, () => plan.reply())
  await mountApp(DocumentWindows, { locale: 'ko' })
})

afterEach(() => {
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

/** Document type codes the operator never sees (WP, TS, TSR, T, D, … next to text or alone). */
const TYPE_CODE = /(^|[^A-Za-z0-9])(WP|TSC|TSR|TS|TR2|TR|NR|DS|DB|T2|D|L|P|N|T|R)(?=$|[^A-Za-z0-9])/
/** What the panel shows as text plus every tooltip and label in it. */
function shown(panel: HTMLElement): string {
  const titles = [...panel.querySelectorAll<HTMLElement>('[title]')].map((node) => node.getAttribute('title'))
  const labels = [...panel.querySelectorAll<HTMLElement>('[aria-label]')].map((node) => node.getAttribute('aria-label'))
  return [panel.textContent ?? '', ...titles, ...labels].join('\n')
}

describe('work plan in the document window', () => {
  it('shows the plan table — quantity boxes, one row per Step by card, no totals tiles — not the MD Viewer', async () => {
    const panel = await open(PLAN)
    expect(q(panel, 'document-window-body')!.getAttribute('data-view')).toBe('work_plan')
    expect(q(panel, 'md-viewer')).toBeNull()
    expect(store.contentReads(PLAN)).toBe(0)
    expect(planRoute.requests).toHaveLength(1)

    const parts = (node: HTMLElement | null, ...classes: string[]) => classes.map((name) => text(node!.querySelector(`.${name}`)))
    expect(q(panel, 'work-plan-totals')).toBeNull()
    expect(q(panel, 'work-plan-sheet')!.firstElementChild!.classList.contains('wp-section')).toBe(true)
    expect(qa(panel, 'work-plan-quantity').map((node) => parts(node, 'wp-quantity-name', 'wp-quantity-value', 'wp-quantity-unit'))).toEqual([
      ['기본 설계', '2', '장'],
      ['작업', '1', '세트'],
      ['테스트', '0', '세트'],
    ])
    expect(qa(panel, 'work-plan-quantity').map((node) => node.classList.contains('wp-quantity--zero'))).toEqual([false, false, true])

    const cards = qa(panel, 'work-plan-card')
    expect(cards.map((card) => [card.getAttribute('data-card'), card.getAttribute('data-started')])).toEqual([
      ['D#1', 'false'],
      ['D#2', 'false'],
      ['T#1', 'true'],
    ])
    expect(qa(panel, 'work-plan-step-type').map(text)).toEqual(['기본 설계 1/2장', '기본 설계 2/2장', '작업 지시서 1세트', '작업 레포트 1세트'])
    expect(qa(panel, 'work-plan-step-provider').map(text)).toEqual(['Claude', '—', 'Codex', 'Codex'])
    expect(qa(panel, 'work-plan-step-provider')[1].getAttribute('title')).toBe('담당 미지정')
    expect(q(panel, 'work-plan-step-review')!.getAttribute('title')).toBe('검수 2회')
    expect(text(q(panel, 'work-plan-step-note'))).toBe('화면 설계')
    expect(qa(panel, 'work-plan-step-instruction').map((node) => node.getAttribute('title'))).toEqual(['사전 지시 있음'])
    expect(q(cards[2], 'work-plan-card-started')!.getAttribute('title')).toBe('시작됨')
    // None of the editor's controls came along: the view has no input, select or button of its own.
    expect(q(panel, 'work-plan-sheet')!.querySelectorAll('input, select, textarea, button')).toHaveLength(0)
  })

  it('shows no type code, key or explanation paragraph — text and tooltips alike', async () => {
    // The check itself catches a code next to Korean text, alone or in a key.
    for (const sample of ['작업계획 (WP)', 'TSR', '레포트·TR', 'T#1', 'D 설계']) expect(sample).toMatch(TYPE_CODE)
    for (const sample of ['작업계획', 'Claude', 'C-1', 'Markdown']) expect(sample).not.toMatch(TYPE_CODE)
    const panel = await open(PLAN)
    expect(shown(panel)).not.toMatch(TYPE_CODE)
    expect(q(panel, 'work-plan-sheet')!.querySelectorAll('p')).toHaveLength(0)
  })

  it('✎ edits the stored plan text in the same window; Save writes it and the table reads the plan again', async () => {
    const panel = await open(PLAN)
    await click(q(panel, 'document-window-edit'))
    const area = q(panel, 'document-window-textarea') as HTMLTextAreaElement
    expect(area.value).toBe(store.files.get(PLAN))
    expect(q(panel, 'work-plan-sheet')).toBeNull()

    const edited = JSON.stringify(planBody('결제 화면'), null, 2)
    plan.reply = () => apiFake.ok(planAnswer(planBody('결제 화면')))
    await type(area, edited)
    await click(q(panel, 'document-window-save'))

    expect(store.saves()).toEqual([[PLAN, edited]])
    expect(q(panel, 'document-window-editor')).toBeNull()
    await waitUntil(() => expect(text(q(panel, 'work-plan-step-note'))).toBe('결제 화면'))
    expect(planRoute.requests).toHaveLength(2)
  })

  it('Cancel drops the edit and the table comes back unchanged', async () => {
    const panel = await open(PLAN)
    await click(q(panel, 'document-window-edit'))
    await click(q(panel, 'document-window-cancel'))
    expect(store.saves()).toEqual([])
    expect(text(q(panel, 'work-plan-step-note'))).toBe('화면 설계')
  })

  it('a plan the server cannot read as a table: one short line and its raw text, still editable with ✎', async () => {
    store.files.set(PLAN, '{ "broken": ')
    plan.reply = () => httpError(409, { code: 'wp_unreadable', reason: 'not_json', revision_no: 3 })
    const panel = await open(PLAN)
    await waitUntil(() => expect(q(panel, 'work-plan-unreadable')).not.toBeNull())
    expect(text(q(panel, 'work-plan-unreadable'))).toContain('표로 읽을 수 없습니다')
    expect(q(panel, 'work-plan-raw')!.textContent).toBe('{ "broken": ')
    expect((q(panel, 'document-window-edit') as HTMLButtonElement).disabled).toBe(false)
  })

  it('any other failed read hands the document to the MD Viewer', async () => {
    plan.reply = () => httpError(422)
    store.files.set(PLAN, `${FRONT}\n# 계획 원문\n`)
    const panel = await open(PLAN)
    await waitUntil(() => expect(q(panel, 'work-plan-body')!.getAttribute('data-state')).toBe('fallback'))
    await waitUntil(() => expect(q(panel, 'md-viewer-content')!.querySelector('h1')!.textContent).toBe('계획 원문'))
  })
})
