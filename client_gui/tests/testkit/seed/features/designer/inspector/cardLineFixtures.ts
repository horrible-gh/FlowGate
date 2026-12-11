// Card line data of the Inspector documents tab: lines, cards, the Graph around a card, and the server that answers nothing but the card settings.
import type { VueWrapper } from '@vue/test-utils'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { apiFake, type RecordedRequest, type RouteHandle } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { selectionOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { settle } from '@testkit/time/settle'

export const CARD_FLOW = 'flowgate.v02.0056'

/** The id of a document of the card Flow. */
export const cardDoc = (seq: string, type: string): string => `${CARD_FLOW}.${seq}-${type}`

/** One card line. A line with a document is a draft; a `report` line is the run's, any other the person's. */
export function cardLine(slot: string, docType: string, docId: string | null, fields: Partial<FlowGraphCardDocument> = {}): FlowGraphCardDocument {
  return { slot, docType, author: slot === 'report' ? 'run' : 'human', docId, title: `카드 · ${slot}`, status: docId ? 'draft' : null, docReviewStatus: null, ...fields }
}

/** A task card (a Graph document node) with the given lines. */
export function cardNode(key: string, docType: string, lines: FlowGraphCardDocument[], fields: Partial<FlowGraphNode> = {}): FlowGraphNode {
  return {
    id: key,
    kind: 'task',
    title: '작업 카드',
    state: 'draft',
    docType,
    x: 0,
    y: 0,
    definition: { nodeType: 'document', docType, paletteItemId: null, label: '작업 카드', assignee: null, rootBound: false },
    document: null,
    cardDocuments: lines,
    ...fields,
  }
}

/** A Graph Flow (or another ownership) holding only the given card. */
export function cardGraph(node: FlowGraphNode, viewMode = 'draft', ownership = 'graph', baseRevisionNo: number | null = 1, flowId = CARD_FLOW): FlowGraph {
  return {
    flowId,
    nodes: [node],
    edges: [],
    ownership,
    viewMode,
    draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo },
  }
}

/** The card settings read as the server sends it: the instruction line is used (`use`) or left out (`omit`). */
export function cardSettingsBody(instruction: 'use' | 'omit' = 'use', scenarioPreApproval?: boolean): Record<string, unknown> {
  return {
    card_kind: 'run',
    locked: false,
    fields: {
      instruction: { value: instruction, stored: instruction === 'omit' ? 'omit' : null, default: 'use', choices: ['use', 'omit'] },
      // F172-4: the scenario line draws its ✓ only with `scenario_pre_approval`; left out, the field is not sent.
      ...(scenarioPreApproval === undefined ? {} : { scenario_pre_approval: { value: scenarioPreApproval, stored: scenarioPreApproval, default: false } }),
    },
  }
}

/** The card settings read route. */
export const CARD_SETTINGS_ROUTE = 'GET /api/v1/flows/:flow/nodes/:node/settings'

/**
 * Answer every other read with "not found" and the card settings read with `settings` (default: the instruction used).
 * The Inspector features read much more than the lines need; their failure leaves the lines as they are.
 */
export function serveCardLinesOnly(settings = apiFake.ok(cardSettingsBody())): RouteHandle {
  answerReadsNotFound()
  return apiFake.on(CARD_SETTINGS_ROUTE, settings)
}

/** The card settings reads sent so far. */
export function settingsReads(): RecordedRequest[] {
  return apiFake.requests.filter((request) => request.method === 'GET' && /^\/api\/v1\/flows\/[^/]+\/nodes\/[^/]+\/settings$/.test(request.path))
}

/** Mount the Inspector Frame on a card (of the Graph Flow around it unless a Graph is given) and wait until its reads are answered. */
export async function mountCardFrame(node: FlowGraphNode, graph: FlowGraph = cardGraph(node)): Promise<VueWrapper> {
  const { wrapper } = await mountApp(DesignerInspector, { props: { selection: selectionOf(graph, node.id) } })
  await settle()
  return wrapper
}

/** Select another state of a card (or another card) in a mounted Frame. */
export async function reselectCard(frame: VueWrapper, node: FlowGraphNode, graph: FlowGraph = cardGraph(node)): Promise<void> {
  await frame.setProps({ selection: selectionOf(graph, node.id) })
  await settle()
}
