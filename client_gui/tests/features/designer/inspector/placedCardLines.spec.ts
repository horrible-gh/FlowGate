import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import type { FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { closeAllDocumentWindows, documentWindowList } from '@/features/documentWindow'
import { closeAllWorkPlanEditWindows, workPlanEditWindowList } from '@/features/workPlanWindow'
import { mountCardFrame, serveCardLinesOnly } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { reflectionServer } from '@testkit/seed/features/designer/inspector/features/taskCard/reflectionServer'
import {
  PLACED_CARDS,
  placedCard,
  placedDoc,
  placedGraph,
  placedLine,
  placedNode,
} from '@testkit/seed/features/designer/inspector/placedCards'

beforeEach(() => {
  serveCardLinesOnly()
  reflectionServer(0)
  closeAllDocumentWindows()
  closeAllWorkPlanEditWindows()
})

function mountFrame(node: FlowGraphNode): Promise<VueWrapper> {
  // A current test card has a separate T brief, not a duplicate TS instruction row.
  const current = node.docType === 'TS' ? {
    ...node,
    cardDocuments: [
      { ...placedLine('brief', 'T', placedDoc('0017', 'T'), 'human'), instructionOmitted: false },
      ...node.cardDocuments!.filter(line => line.slot !== 'instruction'),
    ],
  } : node
  return mountCardFrame(current, placedGraph(current))
}

const lines = (w: VueWrapper) => w.findAll('[data-test="designer-inspector-body"] [data-test="inspector-slot"]')
const documentLines = (w: VueWrapper) => lines(w).filter(row => row.attributes('data-slot') !== 'reflection')
const names = (w: VueWrapper) => lines(w).map((row) => row.get('[data-test="inspector-slot-name"]').text())
const openedWindows = () => documentWindowList().map((win) => [win.docId, win.mode])

// Type codes a line name must not carry (WP, TS, TSC, TSR, D, L, P, DB ...).
const TYPE_CODE = /\b(?:R|B|M|WP|DS|D|P|L|DB|N|NR|T|TR|T2|TR2|TS|TSC|TSR|AC)\b/

const CARDS_WITH_LINE_DETAILS = PLACED_CARDS.filter(({ node }) => node.docType !== 'TS')
const CARDS_OPENING_DOCUMENT_WINDOWS = PLACED_CARDS.filter((entry) => entry.card !== 'work plan' && entry.node.docType !== 'TS')

describe('the documents tab of a card just placed', () => {
  // The work plan line has no edit button: its document icon and name are the one way in.
  it.each(CARDS_WITH_LINE_DETAILS)('$card: shows empty-body information, history, open and edit on the placed card', async ({ card, node, section, names: expected, docs }) => {
    const w = await mountFrame(node)
    // The card's memos follow its lines in a draft Flow too.
    expect(w.findAll('[data-test="designer-inspector-section"]').map((part) => part.attributes('data-key'))).toEqual(
      card === 'custom without a document' ? [section, 'commandCard', 'cardMemo'] : [section, 'cardMemo'],
    )
    const hasReflection = section === 'taskCard'
    expect(names(w)).toEqual(hasReflection ? [...expected, '반영결과'] : [...expected])
    if (hasReflection) {
      const reflection = w.get('[data-test="inspector-reflection-line"]')
      expect(reflection.attributes('data-empty')).toBe('true')
      expect(reflection.find('[data-test="inspector-slot-edit"]').exists()).toBe(false)
      expect(reflection.get('[data-test="inspector-reflection-download"]').attributes('disabled')).toBeDefined()
    }
    const shown = documentLines(w)
    expect(shown.map((row) => row.get('[data-test="inspector-slot-name"]').text())).toEqual([...expected])
    expect(shown.map((row) => row.attributes('data-doc'))).toEqual(docs ?? node.cardDocuments!.map((own) => own.docId))
    for (const row of shown) {
      expect(row.attributes('data-empty')).toBe('false')
      // An empty body is different from a missing document.
      const isBlankDocument = card !== 'work plan' && row.attributes('data-kind') !== 'result'
      if (!isBlankDocument) expect(row.find('[data-test="inspector-slot-state"]').exists()).toBe(false)
      else expect(row.get('[data-test="inspector-slot-state"]').text()).toBe('본문 비어 있음')
      const history = row.get('[data-test="inspector-slot-history"]')
      expect([history.attributes('data-icon'), history.attributes('title'), history.text()]).toEqual(['history', '검수·반려 이력', ''])
      const name = row.get('[data-test="inspector-slot-name"]')
      expect(name.element.tagName).toBe('BUTTON')
      expect(TYPE_CODE.test(name.text())).toBe(false)
      const open = row.get('[data-test="inspector-slot-open"]')
      expect([open.attributes('data-icon'), open.attributes('title'), open.text()]).toEqual([isBlankDocument ? 'document-blank' : 'document', '열기', ''])
      if (card === 'work plan') expect(row.find('[data-test="inspector-slot-edit"]').exists()).toBe(false)
      else expect(row.get('[data-test="inspector-slot-edit"]').attributes('title')).toBe('편집')
    }
    const body = w.get('[data-test="designer-inspector-body"]').text()
    for (const word of ['아직 없음', '↗', '설명 대기', '설계 카드는 아직 비워 두었습니다', '작성 필요', '＋']) expect(body).not.toContain(word)
  })

  it.each(CARDS_OPENING_DOCUMENT_WINDOWS)('$card: opens empty documents straight in the editor from the name, document icon and edit', async ({ node }) => {
    const w = await mountFrame(node)
    const shown = documentLines(w)
    const first = shown[0]!
    const last = shown[shown.length - 1]!
    await first.get('[data-test="inspector-slot-name"]').trigger('click')
    expect(openedWindows()).toEqual([[first.attributes('data-doc'), 'edit']])
    closeAllDocumentWindows()
    // Empty documents open for editing; the AI delegation result opens in view mode.
    await last.get('[data-test="inspector-slot-open"]').trigger('click')
    expect(openedWindows()).toEqual([[last.attributes('data-doc'), last.attributes('data-kind') === 'result' ? 'view' : 'edit']])
    closeAllDocumentWindows()
    await last.get('[data-test="inspector-slot-edit"]').trigger('click')
    expect(openedWindows()).toEqual([[last.attributes('data-doc'), 'edit']])
  })

  it('opens the work plan in its one work plan edit window from the name and the document icon, with no document window and no edit button', async () => {
    const w = await mountFrame(placedCard('work plan').node)
    const plan = lines(w)[0]!
    expect(plan.find('[data-test="inspector-slot-edit"]').exists()).toBe(false)
    for (const button of ['inspector-slot-name', 'inspector-slot-open']) {
      await plan.get(`[data-test="${button}"]`).trigger('click')
      expect(workPlanEditWindowList().map((win) => win.docId), button).toEqual([placedDoc('0003', 'WP')])
      expect(openedWindows()).toEqual([])
    }
  })

  it('gives the test card the instruction and scenario lines only: no report line and no run buttons', async () => {
    const w = await mountFrame(placedCard('test').node)
    expect(names(w)).toEqual(['지시서', '시나리오'])
    expect(lines(w).map((row) => row.attributes('data-slot'))).toEqual(['brief', 'scenario'])
    expect(w.find('[data-test="inspector-slot-edit"]').exists()).toBe(false)
    const scenario = lines(w)[1]!
    expect(scenario.get('[data-test="test-card-scenario-open"]').attributes('title')).not.toBe('연결 예정')
    // [다운로드] keeps its place and is not shown yet.
    expect(scenario.get('[data-test="test-card-scenario-download"]').attributes('aria-hidden')).toBe('true')
    for (const gone of ['test-spec-run', 'test-spec-stop', 'test-spec-cancel', 'test-spec-history', 'test-spec-follow', 'test-card-report-open']) expect(w.find(`[data-test="${gone}"]`).exists(), gone).toBe(false)
  })

  it('the empty test brief has its own edit action', async () => {
    const w = await mountFrame(placedCard('test').node)
    expect(w.get('[data-test="test-card-brief-edit"]').attributes('disabled')).toBeUndefined()
    expect(w.get('[data-test="test-card-brief-state"]').attributes('data-state')).toBe('blank')
    expect(w.find('[data-test="test-card-brief-open"]').exists()).toBe(false)
  })

  it('shows the AI delegation line of a requirement card only while the server keeps its line', async () => {
    const off = await mountFrame(placedCard('requirement').node)
    expect(names(off)).toEqual(['요구사항'])
    off.unmount()
    const on = await mountFrame(placedCard('requirement with AI delegation on').node)
    const delegation = lines(on)[1]!
    expect(delegation.attributes('data-kind')).toBe('result')
    expect(delegation.attributes('data-doc')).toBe(placedDoc('0002', 'M'))
  })

  it('still shows the two lines of a test card without a bound document, with no empty tab', async () => {
    const w = await mountFrame({ ...placedCard('test').node, document: null })
    expect(lines(w).map((row) => row.attributes('data-doc'))).toEqual([placedDoc('0017', 'T'), placedDoc('0015', 'TS')])
    expect(w.find('[data-test="designer-inspector-tab-state"]').exists()).toBe(false)
    expect(w.find('[data-test="test-spec-details"]').exists()).toBe(false)
  })

  it('keeps the place of a line whose document is gone, saying so in the line with nothing to open', async () => {
    const node = placedNode('gn_t', 'document', 'T', [
      placedLine('instruction', 'T', placedDoc('0009', 'T'), 'human'),
      { ...placedLine('report', 'TR', placedDoc('0010', 'TR'), 'run'), docId: null },
    ])
    const w = await mountFrame(node)
    const report = lines(w)[1]!
    expect(report.attributes('data-empty')).toBe('true')
    expect(report.get('[data-test="inspector-slot-state"]').text()).toBe('문서 없음')
    expect(report.find('[data-test="inspector-slot-open"]').exists()).toBe(false)
    expect(report.find('[data-test="inspector-slot-history"]').exists()).toBe(false)
    expect(report.get('[data-test="inspector-slot-name"]').element.tagName).toBe('SPAN')
  })

  it('follows the states of the documents: a report waiting for review is the line to look at', async () => {
    const node = placedNode('gn_t', 'document', 'T', [
      { ...placedLine('instruction', 'T', placedDoc('0009', 'T'), 'human'), status: 'closed', docReviewStatus: 'approved', hasBody: true },
      { ...placedLine('report', 'TR', placedDoc('0010', 'TR'), 'run'), status: 'open', docReviewStatus: 'pending_review', hasBody: true },
    ])
    const w = await mountFrame(node)
    const [instruction, report] = lines(w)
    expect(instruction!.get('[data-test="inspector-slot-state"]').text()).toBe('승인됨')
    expect(instruction!.get('[data-test="inspector-slot-state"]').classes()).toContain('is-quiet')
    expect(report!.get('[data-test="inspector-slot-state"]').attributes('data-tone')).toBe('warning')
    expect(report!.get('[data-test="inspector-slot-state"]').text()).toBe('검수 대기')
    expect(report!.classes()).toContain('is-focus')
  })

  it('shows no author badge on the work plan card and no retired deploy action', async () => {
    const w = await mountFrame(placedCard('work plan').node)
    const header = w.get('[data-test="designer-inspector-header"]')
    expect(w.find('[data-test="work-plan-author"]').exists()).toBe(false)
    expect(header.text()).not.toContain('작성 사람')
    expect(header.find('[data-test="work-plan-deploy"]').exists()).toBe(false)
  })
})
