// The work plan card of the Inspector Frame mounted next to the windows host: the card's selections in a Graph Flow, the screen readers
// of the plan line and of the edit and Step windows, and the clicks and typing the specs share.
import type { VueWrapper } from '@vue/test-utils'
import type { FlowGraph, FlowGraphCardDocument, FlowGraphNode, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import type { InspectorHostIntent } from '@/features/designer/inspector/inspectorHost'
import { WorkPlanEditWindows, workPlanEditWindowList } from '@/features/workPlanWindow'
import { workPlanStepWindowList } from '@/features/workPlanWindow/workPlanStepEditWindows'
import { mountApp } from '@testkit/mount/mountApp'
import { selectionOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { PLAN_DOC, PLAN_FLOW } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

/** Another Flow of the project, open in the Designer. */
export const OTHER_FLOW = 'flowgate.v02.0099'

/** One document line of a card: the plan line is written by a person, every other line by a run. */
function cardLine(slot: string, docType: string, docId: string | null): FlowGraphCardDocument {
  return {
    slot,
    docType,
    author: slot === 'plan' ? 'human' : 'run',
    docId,
    title: slot === 'plan' ? '작업계획 — 설계 1장 · 작업 2세트' : '전개',
    status: 'open',
    docReviewStatus: docId ? 'pending_review' : null,
  }
}

function cardNode(id: string, docType: string, lines: FlowGraphCardDocument[], kind = 'plan'): FlowGraphNode {
  const first = lines.find((line) => line.author === 'human' && line.docId) ?? null
  return {
    id,
    kind,
    title: '작업계획 카드',
    state: 'draft',
    docType,
    x: 0,
    y: 0,
    structureEditable: true,
    definition: { nodeType: 'document', docType, paletteItemId: null, label: '작업계획 카드', assignee: null, rootBound: false },
    document: first ? { docId: first.docId!, typeCode: first.docType, seq: 6, title: first.title, docReviewStatus: 'pending_review', status: 'open', supersedes: [] } : null,
    cardDocuments: lines,
  }
}

/** A work plan card with its plan document and its deployment document. */
export const PLAN_CARD = cardNode('gn_wp', 'WP', [cardLine('plan', 'WP', PLAN_DOC), cardLine('deploy', 'M', `${PLAN_FLOW}.0007-M`)])
/** A work plan card whose plan has not been written yet. */
export const EMPTY_PLAN_CARD = cardNode('gn_wp', 'WP', [cardLine('plan', 'WP', null), cardLine('deploy', 'M', null)])
/** A task card of the same Flow. */
export const TASK_CARD = cardNode('gn_task', 'T', [cardLine('instruction', 'T', `${PLAN_FLOW}.0009-T`), cardLine('report', 'TR', `${PLAN_FLOW}.0010-TR`)], 'task')

function graphOf(nodes: FlowGraphNode[], viewMode: string, flowId: string): FlowGraph {
  return {
    flowId,
    nodes,
    edges: [],
    ownership: 'graph',
    viewMode,
    draft: { version: 1, editable: viewMode === 'draft', confirmable: true, blockedReason: null, baseRevisionNo: null },
  } as FlowGraph
}

export interface ConnectSelectionOptions {
  viewMode?: string
  /** The run lock the Center session puts on the selection. */
  editLock?: 'run' | 'unknown' | null
  /** The cards of the Flow (the selected card alone by default). */
  nodes?: FlowGraphNode[]
  flowId?: string
}

/** The selection of a card of a Graph Flow (the plan's Flow by default, shown as its draft). */
export function connectSelection(node: FlowGraphNode, options: ConnectSelectionOptions = {}): FlowGraphSelection {
  const graph = graphOf(options.nodes ?? [node], options.viewMode ?? 'draft', options.flowId ?? PLAN_FLOW)
  return { ...selectionOf(graph, node.id), editLock: options.editLock ?? null }
}

export interface ConnectScreen {
  /** The Inspector Frame. */
  frame: VueWrapper
  /** The windows host the Frame opens the plan in. */
  host: VueWrapper
  /** The Host intents the Frame sent, in order (clear it with `length = 0`). */
  intents: InspectorHostIntent[]
}

/** Mount the windows host and then the Frame on a selection, and let both settle. `props` adds Frame props. */
export async function mountConnect(selection: FlowGraphSelection | null, props: Record<string, unknown> = {}): Promise<ConnectScreen> {
  const frames = projectEventFrames()
  const { wrapper: host } = await mountApp(WorkPlanEditWindows)
  const intents: InspectorHostIntent[] = []
  const { wrapper: frame } = await mountApp(DesignerInspector, {
    props: { selection, ...props },
    attrs: { onHost: (intent: InspectorHostIntent) => intents.push(intent) },
  })
  frames.open()
  await settle(3)
  return { frame, host, intents }
}

// --- Readers ---------------------------------------------------------------------------------------------------

/** The element with a `data-test` (anywhere in the document, windows included). */
export const byDataTest = (id: string, root: ParentNode = document.body) => root.querySelector<HTMLElement>(`[data-test="${id}"]`)
/** The plan line of the card's documents area. */
export const planLine = () => byDataTest('inspector-work-plan')!.querySelector<HTMLElement>('[data-test="inspector-slot"][data-slot="plan"]')!
/** A Step row of the edit window, by its row id (`c_t1|main`). */
export const editStepRow = (id: string) => document.body.querySelector<HTMLElement>(`[data-test="wp-edit-step"][data-row="${id}"]`)!
export const cardBox = (id: string) => document.body.querySelector<HTMLElement>(`[data-test="wp-edit-card"][data-card="${id}"]`)!
/** The nth open Step window. */
export const stepWindow = (index = 0) => document.body.querySelector<HTMLElement>(`[data-test="wp-step-window"][data-window="${workPlanStepWindowList()[index].id}"]`)!
/** The document ids of the open edit windows. */
export const openedPlans = () => workPlanEditWindowList().map((win) => win.docId)
export const isDisabled = (node: HTMLElement | null) => (node as HTMLButtonElement | HTMLInputElement).disabled
export const stepTextValue = () => (byDataTest('wp-step-text', stepWindow()) as HTMLTextAreaElement).value
export const stepNoteValue = (rowId = 'c_t2|main') => (byDataTest('wp-edit-step-note', editStepRow(rowId)) as HTMLInputElement).value

// --- Actions ---------------------------------------------------------------------------------------------------

export async function pressElement(node: HTMLElement | null): Promise<void> {
  if (!node) throw new Error('pressElement: the element is not on the screen')
  node.click()
  await settle(3)
}

export async function typeInto(node: HTMLElement | null, value: string): Promise<void> {
  if (!node) throw new Error('type: the element is not on the screen')
  ;(node as HTMLInputElement).value = value
  node.dispatchEvent(new Event('input', { bubbles: true }))
  await settle(3)
}

/** Choose a file in a hidden file input the way the browser's file picker does: the input's `files` holds it, then `change` is fired. */
export async function chooseFile(input: HTMLElement | null, file: File): Promise<void> {
  if (!input) throw new Error('chooseFile: the file input is not on the screen')
  Object.defineProperty(input, 'files', { configurable: true, value: [file] })
  input.dispatchEvent(new Event('change', { bubbles: true }))
  await settle(3)
}

/** Press the plan line's name (or its document icon) and let the edit window read the plan. */
export async function openFromLine(button = 'inspector-slot-name'): Promise<void> {
  await pressElement(planLine().querySelector<HTMLElement>(`[data-test="${button}"]`))
}
