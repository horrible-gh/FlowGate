import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import type { FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { DocumentWindows, closeAllDocumentWindows, documentAiWindowList, documentWindowList } from '@/features/documentWindow'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { CARD_FLOW, cardDoc, cardGraph, cardLine, cardNode, mountCardFrame, serveCardLinesOnly } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { reflectionServer } from '@testkit/seed/features/designer/inspector/features/taskCard/reflectionServer'
import { settle } from '@testkit/time/settle'

let frame: VueWrapper | null = null

beforeEach(async () => {
  serveCardLinesOnly()
  reflectionServer(0)
  closeAllDocumentWindows()
  await mountApp(DocumentWindows)
})

async function mountFrame(node: FlowGraphNode, viewMode?: string): Promise<VueWrapper> {
  frame = await mountCardFrame(node, cardGraph(node, viewMode))
  return frame
}

const rows = () => frame!.findAll('[data-test="designer-inspector-body"] [data-test="inspector-slot"]')
const row = (slot: string) => frame!.get(`[data-test="designer-inspector-body"] [data-test="inspector-slot"][data-slot="${slot}"]`)
// The AI call action is an icon button: its words are its tooltip.
const actions = (slot: string) => row(slot).findAll('[data-test="inspector-slot-action"]').map((button) => [button.attributes('data-action'), button.text() || button.attributes('title')])
const openedWindows = () => documentWindowList().map((win) => [win.docId, win.mode])

/** A task card: the instruction written but empty (no body), the report without a document. */
const TASK = cardNode('gn_t', 'T', [
  cardLine('instruction', 'T', cardDoc('0011', 'T'), { hasBody: false, reviewCount: 0, rejectionCount: 0, historyCount: 0 }),
  cardLine('report', 'TR', null, { hasBody: false, reviewCount: 0, rejectionCount: 0, historyCount: 0 }),
])

describe('the three states of a card line on the documents tab', () => {
  it('shows a blank line with its muted words and hollow document icon, and opens the editor from its name and icon', async () => {
    await mountFrame(TASK)
    const instruction = row('instruction')
    expect(instruction.attributes('data-blank')).toBe('true')
    expect(instruction.classes()).toContain('is-blank')
    expect(instruction.classes()).not.toContain('is-empty')
    expect(instruction.attributes('title')).toBe('본문 비어 있음')
    const words = instruction.get('[data-test="inspector-slot-state"]')
    expect(words.text()).toBe('본문 비어 있음')
    expect(words.attributes('data-kind')).toBe('blank')
    expect(words.classes()).toContain('is-empty-text')
    // The line without a document on the same card says another thing: the two never read the same.
    const report = row('report')
    expect(report.get('[data-test="inspector-slot-state"]').text()).toBe('문서 없음')
    expect(report.get('[data-test="inspector-slot-state"]').attributes('data-kind')).toBe('empty')
    expect(report.classes()).toContain('is-empty')
    expect(report.classes()).not.toContain('is-blank')
    expect(instruction.get('[data-test="inspector-slot-open"]').attributes('data-icon')).toBe('document-blank')
    await instruction.get('[data-test="inspector-slot-name"]').trigger('click')
    expect(openedWindows()).toEqual([[cardDoc('0011', 'T'), 'edit']])
    closeAllDocumentWindows()
    await row('instruction').get('[data-test="inspector-slot-open"]').trigger('click')
    expect(openedWindows()).toEqual([[cardDoc('0011', 'T'), 'edit']])
  })

  it('shows a missing line with its write action, a usual line with neither, and never a blank M or WP line', async () => {
    await mountFrame(TASK)
    const report = row('report')
    expect(report.attributes('data-empty')).toBe('true')
    expect(report.get('[data-test="inspector-slot-state"]').text()).toBe('문서 없음')
    expect(actions('report')).toEqual([['write', '작성']])
    frame!.unmount()
    frame = null
    await mountFrame(cardNode('gn_t', 'T', [cardLine('instruction', 'T', cardDoc('0011', 'T'), { hasBody: true }), cardLine('report', 'TR', cardDoc('0012', 'TR'), { hasBody: true })]))
    expect(rows().map((item) => item.attributes('data-slot'))).toEqual(['instruction', 'report', 'reflection'])
    expect(rows().map((item) => item.attributes('data-blank') ?? 'false')).toEqual(['false', 'false', 'false'])
    expect(rows().map((item) => item.find('[data-test="inspector-slot-state"]').exists())).toEqual([false, false, false])
    const reflection = row('reflection')
    expect(reflection.find('[data-test="inspector-slot-edit"]').exists()).toBe(false)
    expect(reflection.get('[data-test="inspector-reflection-open"]').attributes('disabled')).toBeDefined()
    expect(reflection.get('[data-test="inspector-reflection-download"]').attributes('disabled')).toBeDefined()
    expect(actions('report')).toEqual([['ai_invoke', 'AI 호출']])
    frame!.unmount()
    frame = null
    const plan = {
      ...cardNode('gn_wp', 'WP', [cardLine('plan', 'WP', cardDoc('0003', 'WP'), { hasBody: false }), cardLine('deploy', 'M', cardDoc('0004', 'M'), { hasBody: false })]),
      kind: 'plan',
    }
    await mountFrame(plan)
    // The work plan card shows its plan line only, and never as blank.
    expect(rows().map((item) => item.attributes('data-blank') ?? 'false')).toEqual(['false'])
  })

  it('carries the history count on the history button, with the AI review and rejection split in its hover text', async () => {
    await mountFrame(cardNode('gn_t', 'T', [
      cardLine('instruction', 'T', cardDoc('0011', 'T'), { hasBody: true, reviewCount: 2, rejectionCount: 1, historyCount: 3 }),
      cardLine('report', 'TR', null),
    ]))
    const history = row('instruction').get('[data-test="inspector-slot-history"]')
    expect(history.get('[data-test="inspector-history-count"]').text()).toBe('3')
    expect(history.attributes('title')).toBe('검수·반려 이력 3건 (AI 검수 2 · 반려 1)')
    i18n.global.locale.value = 'en'
    await settle()
    expect(row('instruction').get('[data-test="inspector-slot-history"]').attributes('title')).toBe('Review history · 3 (AI reviews 2 · rejections 1)')
  })

  it('shows no history count when the server sent none or 0', async () => {
    await mountFrame(cardNode('gn_t', 'T', [
      cardLine('instruction', 'T', cardDoc('0011', 'T')),
      cardLine('report', 'TR', cardDoc('0012', 'TR'), { historyCount: 0, reviewCount: 0, rejectionCount: 0 }),
    ]))
    expect(row('instruction').find('[data-test="inspector-history-count"]').exists()).toBe(false)
    expect(row('report').find('[data-test="inspector-history-count"]').exists()).toBe(false)
  })

  it('offers no row action in a read-only view or on a card not saved yet', async () => {
    await mountFrame(TASK, 'revision')
    expect(actions('report')).toEqual([])
    expect(actions('instruction')).toEqual([])
    frame!.unmount()
    frame = null
    await mountFrame({ ...TASK, id: 'tmp_new' })
    expect(actions('report')).toEqual([])
  })
})

describe('the AI call action of a document line', () => {
  it('opens the document AI call window without starting anything', async () => {
    apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [{ id: 'aip_opus', name: 'Opus' }], default_provider_id: 'aip_opus' }))
    apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false }))
    await mountFrame(cardNode('gn_t', 'T', [cardLine('instruction', 'T', cardDoc('0011', 'T'), { hasBody: true }), cardLine('report', 'TR', null)]))
    expect(actions('instruction')).toEqual([['ai_invoke', 'AI 호출']])
    expect(row('instruction').get('[data-action="ai_invoke"]').attributes('data-icon')).toBe('robot')
    expect(row('instruction').get('[data-action="ai_invoke"]').attributes('aria-label')).toBe('AI 호출')
    await row('instruction').get('[data-test="inspector-slot-action"][data-action="ai_invoke"]').trigger('click')
    await settle()
    expect(documentAiWindowList().map((win) => [win.docId, win.request.groupId, win.request.name])).toEqual([[cardDoc('0011', 'T'), CARD_FLOW, '지시서']])
    expect(document.body.querySelector('[data-test="document-ai-window"]')).not.toBeNull()
    expect(apiFake.requests.filter((request) => request.method === 'POST')).toEqual([])
  })
})
