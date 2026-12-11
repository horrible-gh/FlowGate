import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import type { FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { DocumentWindows, closeAllDocumentWindows, documentWindowList, slotWriteWindowList, writtenCardLines } from '@/features/documentWindow'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  CARD_FLOW,
  cardDoc,
  cardLine,
  cardNode,
  mountCardFrame,
  reselectCard,
  serveCardLinesOnly,
} from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { settle } from '@testkit/time/settle'

const WRITE_ROUTE = 'POST /api/v1/flows/:flow/nodes/:node/slots/:slot/document'

let frame: VueWrapper | null = null

beforeEach(async () => {
  serveCardLinesOnly()
  closeAllDocumentWindows()
  await mountApp(DocumentWindows)
})

const row = (slot: string) => frame!.get(`[data-test="designer-inspector-body"] [data-test="inspector-slot"][data-slot="${slot}"]`)
const actions = (slot: string) => row(slot).findAll('[data-test="inspector-slot-action"]').map((button) => [button.attributes('data-action'), button.text() || button.attributes('title')])
const hostIntents = () => (frame!.emitted('host') ?? []).map(([intent]) => intent)
const body = (selector: string) => document.body.querySelector<HTMLElement>(selector)
const text = (node: Element | null | undefined) => node?.textContent?.replace(/\s+/g, ' ').trim() ?? null
const writeRequests = () => apiFake.requests.filter((request) => request.method === 'POST')

async function click(node: HTMLElement | null): Promise<void> {
  if (!node) throw new Error('nothing to click')
  node.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await settle()
}

async function typeInto(selector: string, value: string): Promise<void> {
  const area = body(selector) as HTMLTextAreaElement | null
  if (!area) throw new Error(`no ${selector}`)
  area.value = value
  area.dispatchEvent(new Event('input', { bubbles: true }))
  await settle()
}

/** A server refusal in the Graph envelope. */
const refusal = (status: number, code: string, message = '', params: Record<string, unknown> = {}) => httpError(status, { ok: false, error: { code, message, params } })

/** A task card: the instruction written but empty (no body), the report without a document. */
const TASK = cardNode('gn_t', 'T', [
  cardLine('instruction', 'T', cardDoc('0011', 'T'), { hasBody: false, reviewCount: 0, rejectionCount: 0, historyCount: 0 }),
  cardLine('report', 'TR', null, { hasBody: false, reviewCount: 0, rejectionCount: 0, historyCount: 0 }),
])

const WRITTEN = {
  slot: 'report',
  doc_type: 'TR',
  author: 'run',
  doc_id: cardDoc('0021', 'TR'),
  title: '레포트',
  status: 'open',
  doc_review_status: 'pending_review',
  has_body: true,
  review_count: 0,
  rejection_count: 0,
  history_count: 0,
}

async function mountFrame(node: FlowGraphNode): Promise<VueWrapper> {
  frame = await mountCardFrame(node)
  return frame
}

async function pressWrite(slot: string): Promise<void> {
  await row(slot).get('[data-test="inspector-slot-action"][data-action="write"]').trigger('click')
  await settle()
}

async function openWrite(): Promise<HTMLElement> {
  await mountFrame(TASK)
  await pressWrite('report')
  expect(slotWriteWindowList().map((win) => win.key)).toEqual([`${CARD_FLOW}\ngn_t\nreport`])
  return body('[data-test="slot-write-window"]')!
}

describe('write window of a card line', () => {
  it('opens the write window of the line and makes nothing until save', async () => {
    const win = await openWrite()
    expect(win.getAttribute('data-slot')).toBe('report')
    expect(text(body('[data-test="slot-write-heading"]'))).toContain('레포트 작성')
    expect(text(body('[data-test="slot-write-card"]'))).toBe('작업 카드')
    expect(writeRequests()).toEqual([])
  })

  it('posts the text on save, shows the 201 line at once, reads the Canvas again and closes the window', async () => {
    await openWrite()
    apiFake.on(WRITE_ROUTE, apiFake.ok({ ok: true, flow_id: CARD_FLOW, node_key: 'gn_t', slot: 'report', doc_type: 'TR', doc_id: WRITTEN.doc_id, bound_as_result: true, line: WRITTEN }, 201))
    await typeInto('[data-test="slot-write-textarea"]', '# 결과\n본문')
    await click(body('[data-test="slot-write-save"]'))
    expect(writeRequests().map((request) => [request.path, request.body])).toEqual([[`/api/v1/flows/${CARD_FLOW}/nodes/gn_t/slots/report/document`, { content: '# 결과\n본문' }]])
    expect(slotWriteWindowList()).toEqual([])
    expect(hostIntents()).toContainEqual({ kind: 'refresh-flow', flowId: CARD_FLOW })
    // Before any Canvas read: the row shows the written document, its state from the 201 line.
    const report = row('report')
    expect(report.attributes('data-doc')).toBe(WRITTEN.doc_id)
    expect(report.attributes('data-empty')).toBe('false')
    expect(report.get('[data-test="inspector-slot-state"]').text()).toBe('검수 대기')
    expect(writtenCardLines(CARD_FLOW, 'gn_t')).toHaveLength(1)
    // The Canvas read shows it: the written line is settled.
    await reselectCard(frame!, cardNode('gn_t', 'T', [TASK.cardDocuments![0]!, cardLine('report', 'TR', WRITTEN.doc_id, { status: 'open', docReviewStatus: 'pending_review', hasBody: true })]))
    expect(writtenCardLines(CARD_FLOW, 'gn_t')).toEqual([])
    expect(row('report').attributes('data-doc')).toBe(WRITTEN.doc_id)
  })

  it('makes a result bound to the running card wait for its approval after the Canvas read', async () => {
    const running = { ...TASK, nodeRun: { status: 'open', openedAt: null, finishedAt: null, resultDocId: null, awaitingApproval: false, stage: 'result' } }
    await mountFrame(running as FlowGraphNode)
    await pressWrite('report')
    expect(body('[data-test="slot-write-result-note"]')).not.toBeNull()
    apiFake.on(WRITE_ROUTE, apiFake.ok({ ok: true, doc_id: WRITTEN.doc_id, bound_as_result: true, line: WRITTEN }, 201))
    await typeInto('[data-test="slot-write-textarea"]', '결과')
    await click(body('[data-test="slot-write-save"]'))
    await reselectCard(frame!, {
      ...running,
      cardDocuments: [TASK.cardDocuments![0]!, cardLine('report', 'TR', WRITTEN.doc_id, { status: 'open', docReviewStatus: 'pending_review', hasBody: true })],
      nodeRun: { status: 'review', openedAt: null, finishedAt: null, resultDocId: WRITTEN.doc_id, awaitingApproval: true, stage: 'result' },
    } as FlowGraphNode)
    expect(frame!.get('[data-test="designer-inspector-pill"]').attributes('data-card-state')).toBe('needs_intervention')
  })

  it('makes an empty draft with content null from a blank text', async () => {
    await openWrite()
    apiFake.on(WRITE_ROUTE, apiFake.ok({ ok: true, doc_id: 'd', bound_as_result: false, line: null }, 201))
    await typeInto('[data-test="slot-write-textarea"]', '   ')
    await click(body('[data-test="slot-write-save"]'))
    expect(writeRequests().map((request) => request.body)).toEqual([{ content: null }])
  })

  it('makes a work plan line as an empty plan with no text and content null', async () => {
    await mountFrame({ ...cardNode('gn_wp', 'WP', [cardLine('plan', 'WP', null), cardLine('deploy', 'M', null)]), kind: 'plan' })
    expect(actions('plan')).toEqual([['write', '작성']])
    await row('plan').get('[data-test="inspector-slot-action"]').trigger('click')
    await settle()
    expect(body('[data-test="slot-write-textarea"]')).toBeNull()
    expect(text(body('[data-test="slot-write-contentless"]'))).toBe('빈 작업계획을 만듭니다. 내용은 만든 뒤 편집합니다.')
    apiFake.on(WRITE_ROUTE, apiFake.ok({ ok: true, doc_id: 'd', bound_as_result: false, line: null }, 201))
    await click(body('[data-test="slot-write-save"]'))
    expect(writeRequests().map((request) => [request.path, request.body])).toEqual([[`/api/v1/flows/${CARD_FLOW}/nodes/gn_wp/slots/plan/document`, { content: null }]])
  })
})

describe('refused write of a card line', () => {
  it('opens the named document on slot_has_document after reading the Canvas again, keeping the text', async () => {
    await openWrite()
    apiFake.on(WRITE_ROUTE, refusal(409, 'slot_has_document', '이 행에는 이미 문서가 있습니다', { doc_id: cardDoc('0030', 'TR') }))
    await typeInto('[data-test="slot-write-textarea"]', '내 글')
    await click(body('[data-test="slot-write-save"]'))
    expect(documentWindowList().map((win) => win.docId)).toEqual([cardDoc('0030', 'TR')])
    expect(hostIntents()).toContainEqual({ kind: 'refresh-flow', flowId: CARD_FLOW })
    expect(body('[data-test="slot-write-notice"]')!.getAttribute('data-key')).toBe('slot_has_document')
    expect((body('[data-test="slot-write-textarea"]') as HTMLTextAreaElement).value).toBe('내 글')
    expect((body('[data-test="slot-write-save"]') as HTMLButtonElement).disabled).toBe(true)
  })

  it('opens the document once the Canvas read shows it when node_token_unavailable names none', async () => {
    await openWrite()
    apiFake.on(WRITE_ROUTE, refusal(409, 'node_token_unavailable', ''))
    await typeInto('[data-test="slot-write-textarea"]', '내 글')
    await click(body('[data-test="slot-write-save"]'))
    expect(documentWindowList()).toEqual([])
    expect(text(body('[data-test="slot-write-notice"]'))).toBe('이 카드의 결과가 이미 등록되었습니다. 등록된 문서를 엽니다.')
    await reselectCard(frame!, cardNode('gn_t', 'T', [TASK.cardDocuments![0]!, cardLine('report', 'TR', cardDoc('0031', 'TR'))]))
    expect(documentWindowList().map((win) => win.docId)).toEqual([cardDoc('0031', 'TR')])
  })

  it.each([
    ['node_in_instruction_stage', '지시 AI가 지시서를 쓰는 중입니다. 끝난 뒤 다시 저장하세요.'],
    ['node_ai_working', '카드의 AI가 작업 중입니다. 끝난 뒤 다시 저장하세요.'],
    ['flow_disposed', '폐기된 플로우라 작성할 수 없습니다.'],
  ])('tells %s in the window with the server message and keeps the window open', async (code, words) => {
    await openWrite()
    apiFake.on(WRITE_ROUTE, refusal(409, code, '서버 안내'))
    await typeInto('[data-test="slot-write-textarea"]', '본문')
    await click(body('[data-test="slot-write-save"]'))
    expect(text(body('[data-test="slot-write-notice"]'))).toBe(`${words} — 서버 안내`)
    expect(slotWriteWindowList()).toHaveLength(1)
    expect((body('[data-test="slot-write-save"]') as HTMLButtonElement).disabled).toBe(false)
    expect(documentWindowList()).toEqual([])
  })

  it('tells an empty_body refusal under the text and clears it on the next edit', async () => {
    await openWrite()
    apiFake.on(WRITE_ROUTE, refusal(422, 'invalid_request', '', { errors: [{ field: 'content', reason: 'empty_body' }] }))
    await click(body('[data-test="slot-write-save"]'))
    expect(text(body('[data-test="slot-write-field-error"]'))).toBe('결과로 등록되는 문서는 본문이 필요합니다.')
    await typeInto('[data-test="slot-write-textarea"]', '본문')
    expect(body('[data-test="slot-write-field-error"]')).toBeNull()
  })
})
