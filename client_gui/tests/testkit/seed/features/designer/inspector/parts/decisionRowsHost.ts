// The decision rows of a card on screen: the slot list drawn with the card's decision resource, as the card parts do, mounted with the
// project stream faked and the Inspector host recording what the rows ask of it.
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { INSPECTOR_HOST } from '@/features/designer/inspector/inspectorHost'
import { toInspectorTarget, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import InspectorSlotList, { type InspectorSlotView } from '@/features/designer/inspector/parts/InspectorSlotList.vue'
import { useCardDocumentDecisions } from '@/features/designer/inspector/useInspectorResource'
import { mountApp } from '@testkit/mount/mountApp'
import { decisionFlow, decisionNode } from '@testkit/seed/features/designer/inspector/parts/decisionServer'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

/** The settings context of a graph draft (what the target hands the decision rows to match the server's context). */
export const decisionContext = { run_id: null, graph_revision_no: null, draft_version: 1 }

/** A line of the card as the Canvas draws it: the document `doc_<slot>` of a run, with its review state as the Canvas knows it. */
export const decisionCanvasLine = (slot: string, status: string | null = null): FlowGraphCardDocument => ({
  slot,
  docType: slot === 'instruction' ? 'T' : 'TR',
  author: 'run',
  docId: `doc_${slot}`,
  title: slot,
  status: 'open',
  docReviewStatus: status,
})

const cardNode: FlowGraphNode = {
  id: decisionNode,
  kind: 'task',
  title: 'A',
  docType: 'T',
  x: 0,
  y: 0,
  definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: 'A', assignee: null, rootBound: false },
  cardDocuments: [decisionCanvasLine('instruction'), decisionCanvasLine('report')],
}

const cardGraph: FlowGraph = {
  flowId: decisionFlow,
  nodes: [cardNode],
  edges: [],
  ownership: 'graph',
  viewMode: 'draft',
  draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
}

/** The target of the card (under another node key when given). */
export const decisionTarget = (key = decisionNode): InspectorTarget =>
  toInspectorTarget({ projectId: 'p', graph: cardGraph, node: { ...cardNode, id: key } })!

/** The two lines of the card as its part draws them. */
export const decisionLines: InspectorSlotView[] = ['instruction', 'report'].map((key) => ({ key, name: key, id: `doc_${key}`, kind: 'document', open: 'enabled' }))

const DecisionRows = defineComponent({
  props: ['target', 'slots', 'editable'],
  setup(props, { slots }) {
    const decisions = useCardDocumentDecisions(() => props.target)
    return () => h(InspectorSlotList, { slots: props.slots, editable: props.editable, decisions }, slots)
  },
})

export interface DecisionScreen {
  wrapper: VueWrapper
  /** The server side of the project event stream (already open). */
  frames: ProjectEventFrames
  /** What the rows asked of the Inspector host, oldest first. */
  hostRequests: unknown[]
}

/** Mount the rows of the card (its target and lines unless given) and wait until the decision read is answered. */
export async function decisionMountRows(props: Record<string, unknown> = {}, locale?: 'ko' | 'en' | 'ja'): Promise<DecisionScreen> {
  const frames = projectEventFrames()
  const hostRequests: unknown[] = []
  const { wrapper } = await mountApp(DecisionRows, {
    props: { slots: decisionLines, target: decisionTarget(), ...props },
    slots: { io: () => h('span', { 'data-test': 'io' }, [h('button', { 'data-test': 'upload' }), h('button', { 'data-test': 'download' }), h('span', { role: 'separator' })]) },
    provide: { [INSPECTOR_HOST as symbol]: { request: (request: unknown) => hostRequests.push(request) } },
    locale,
  })
  frames.open()
  await settle(2)
  return { wrapper, frames, hostRequests }
}

/** The decision buttons of the rows, top to bottom. */
export const decisionButtons = (wrapper: VueWrapper) => wrapper.findAll('[data-test="inspector-document-decision"]')
/** What each decision button would do, top to bottom. */
export const decisionActions = (wrapper: VueWrapper): (string | undefined)[] => decisionButtons(wrapper).map((button) => button.attributes('data-action'))
