// Every kind of card the palette places, as the server answers a draft card right after the save: its lines are empty drafts.
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { cardGraph } from '@testkit/seed/features/designer/inspector/cardLineFixtures'

export const PLACED_FLOW = 'flowgate.v02.0060'

/** The id of a document of the placed cards' Flow. */
export const placedDoc = (key: string, type: string): string => `${PLACED_FLOW}.${key}-${type}`

/** A card line as the server answers it right after the card was placed (an empty draft). */
export function placedLine(slot: string, docType: string, docId: string, author: 'human' | 'run'): FlowGraphCardDocument {
  return { slot, docType, author, docId, title: `카드 · ${slot}`, status: 'draft', docReviewStatus: null, hasBody: false, bodyState: 'readable' }
}

/** A draft node just placed, as the shown Graph has it once the save answered its key and lines. */
export function placedNode(key: string, nodeType: string, docType: string | null, lines: FlowGraphCardDocument[]): FlowGraphNode {
  const first = lines.find((candidate) => candidate.author === 'human') ?? lines[0]
  return {
    id: key,
    kind: 'task',
    title: '새 카드',
    state: 'draft',
    docType,
    x: 0,
    y: 0,
    structureEditable: true,
    definition: { nodeType, docType, paletteItemId: null, label: '새 카드', assignee: null, rootBound: false },
    document: first
      ? { docId: first.docId!, typeCode: first.docType, seq: null, title: first.title, docReviewStatus: null, status: 'draft', supersedes: [] }
      : null,
    cardDocuments: lines,
  }
}

/** The draft Flow around a placed card (not assigned to a sequence or a Graph revision yet). */
export const placedGraph = (node: FlowGraphNode): FlowGraph => cardGraph(node, 'draft', 'unassigned', null, PLACED_FLOW)

export interface PlacedCard {
  readonly card: string
  /** The registry key of the part that draws the lines. */
  readonly section: string
  readonly node: FlowGraphNode
  /** The names of the lines shown. */
  readonly names: readonly string[]
  /** The documents of the lines shown, when not every card line is shown (the work plan card). */
  readonly docs?: readonly string[]
}

const designCard = (type: string): PlacedCard => ({
  card: `design ${type}`,
  section: 'designCard',
  node: placedNode(`gn_${type.toLowerCase()}`, 'document', type, [
    placedLine('instruction', 'DS', placedDoc('0005', 'DS'), 'human'),
    placedLine('report', type, placedDoc('0006', type), 'run'),
  ]),
  names: ['설계 지시', '설계서'],
})

/** Every kind of card the palette places, with the lines the server makes for it. */
export const PLACED_CARDS: readonly PlacedCard[] = [
  { card: 'requirement', section: 'requirementCard', node: placedNode('gn_r', 'document', 'R', [placedLine('requirement', 'R', placedDoc('0001', 'R'), 'human')]), names: ['요구사항'] },
  {
    card: 'requirement with AI delegation on',
    section: 'requirementCard',
    node: placedNode('gn_r2', 'document', 'R', [placedLine('requirement', 'R', placedDoc('0001', 'R'), 'human'), placedLine('delegation', 'M', placedDoc('0002', 'M'), 'run')]),
    names: ['요구사항', 'AI 위임'],
  },
  {
    card: 'work plan',
    section: 'workPlan',
    node: placedNode('gn_wp', 'document', 'WP', [placedLine('plan', 'WP', placedDoc('0003', 'WP'), 'human'), placedLine('deploy', 'M', placedDoc('0004', 'M'), 'run')]),
    names: ['작업계획'],
    docs: [placedDoc('0003', 'WP')],
  },
  ...['D', 'P', 'L', 'DB'].map(designCard),
  { card: 'research', section: 'researchCard', node: placedNode('gn_n', 'document', 'N', [placedLine('instruction', 'N', placedDoc('0007', 'N'), 'human'), placedLine('report', 'NR', placedDoc('0008', 'NR'), 'run')]), names: ['지시서', '레포트'] },
  { card: 'task', section: 'taskCard', node: placedNode('gn_t', 'document', 'T', [placedLine('instruction', 'T', placedDoc('0009', 'T'), 'human'), placedLine('report', 'TR', placedDoc('0010', 'TR'), 'run')]), names: ['지시서', '레포트'] },
  { card: 'reflection', section: 'taskCard', node: placedNode('gn_t2', 'document', 'T2', [placedLine('instruction', 'T2', placedDoc('0011', 'T2'), 'human'), placedLine('report', 'TR2', placedDoc('0012', 'TR2'), 'run')]), names: ['지시서', '레포트'] },
  // A Custom card holds T / TR documents, so with its instruction bound it is drawn by the task card part; without a bound
  // document the gate part draws the same two lines (Custom without a document, below).
  { card: 'custom', section: 'taskCard', node: placedNode('gn_c', 'custom', null, [placedLine('instruction', 'T', placedDoc('0013', 'T'), 'human'), placedLine('report', 'TR', placedDoc('0014', 'TR'), 'run')]), names: ['지시서', '레포트'] },
  {
    card: 'custom without a document',
    section: 'gateCard',
    node: { ...placedNode('gn_c2', 'custom', null, [placedLine('instruction', 'T', placedDoc('0013', 'T'), 'human'), placedLine('report', 'TR', placedDoc('0014', 'TR'), 'run')]), document: null },
    names: ['지시서', '레포트'],
  },
  {
    card: 'test',
    section: 'testSpec',
    node: placedNode('gn_ts', 'document', 'TS', [
      placedLine('instruction', 'TS', placedDoc('0015', 'TS'), 'human'),
      placedLine('scenario', 'TS', placedDoc('0015', 'TS'), 'run'),
      placedLine('report', 'TSR', placedDoc('0016', 'TSR'), 'run'),
    ]),
    names: ['지시서', '시나리오', '레포트'],
  },
]

/** The placed card of the given name. */
export function placedCard(card: string): PlacedCard {
  const found = PLACED_CARDS.find((candidate) => candidate.card === card)
  if (!found) throw new Error(`no placed card ${card}`)
  return found
}
