// The merge window and the Inspector frame with its merge row, mounted on one card, and the readers the merge specs share.
import type { VueWrapper } from '@vue/test-utils'
import { onTestFinished } from 'vitest'
import { defineComponent, h, type Component } from 'vue'
import type { FlowGraph, FlowGraphNode, FlowGraphNodeRun, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import MergeWindow from '@/features/designer/inspector/features/merge/MergeWindow.vue'
import mergeRegistration from '@/features/designer/inspector/features/merge/register'
import { OPEN_CARD_MERGE_EVENT } from '@/features/designer/inspector/features/merge/mergeModel'
import MergeWindows from '@/features/designer/inspector/features/merge/MergeWindows.vue'
import { closeMergeWindow, mergeWindows } from '@/features/designer/inspector/features/merge/mergeWindows'
import InspectorSlotRow from '@/features/designer/inspector/parts/InspectorSlotRow.vue'
import { toInspectorTarget, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { fixtureRegistry, installInspectorFeatureMessages, registration } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { mountOnRegistry } from '@testkit/seed/features/designer/inspector/frameFixtures'
import { MERGE_ATTEMPT } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'
import type { MergeCard } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

/** The node run of a card whose merge hit a conflict. */
export const MERGE_CONFLICT_RUN: Partial<FlowGraphNodeRun> = { integrationStatus: 'conflict', integrationReason: 'conflict_deferred' }

/** The shell of the window drawn as a plain box, so the window's own content is what the wrapper holds. */
export const mergeShellStub = defineComponent({
  name: 'ModelessShell',
  setup(_props, { slots, expose }) {
    expose({ bringToFront: () => undefined })
    return () => h('div', slots.default?.())
  },
})

/** The Graph selection of a task card of `card`'s flow with the given node run (null: no run). */
export function mergeSelection(card: MergeCard, run: Partial<FlowGraphNodeRun> | null, node = card.node, title = '업로드 대기열 이전'): FlowGraphSelection {
  const graphNode: FlowGraphNode = {
    id: node,
    kind: 'task',
    title,
    state: 'in_progress',
    docType: 'T',
    x: 0,
    y: 0,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: 'doc_t', label: title, assignee: null, rootBound: false },
    document: null,
    slot: null,
    nodeRun: run ? { status: 'review', openedAt: null, finishedAt: null, resultDocId: null, attemptId: MERGE_ATTEMPT, ...run } : null,
  }
  const graph: FlowGraph = { flowId: card.flow, nodes: [graphNode], edges: [], ownership: 'graph', draft: null, viewMode: 'revision' }
  return { projectId: 'flowgate', graph, node: graphNode }
}

/** The Graph selection of a join card of `card`'s flow, titled by its default name (null: no run yet). */
export function joinSelection(card: MergeCard, run: Partial<FlowGraphNodeRun> | null): FlowGraphSelection {
  const { projectId, graph, node } = mergeSelection(card, run ? { status: 'open', ...run } : null, card.node, '합류')
  const joinNode: FlowGraphNode = {
    ...node,
    kind: 'join',
    state: run ? 'in_progress' : 'draft',
    docType: null,
    definition: { nodeType: 'join', docType: null, paletteItemId: 'join', label: '합류', assignee: null, rootBound: false },
  }
  return { projectId, graph: { ...graph, nodes: [joinNode] }, node: joinNode }
}

export function mergeTarget(card: MergeCard, run: Partial<FlowGraphNodeRun> | null): InspectorTarget {
  const target = toInspectorTarget(mergeSelection(card, run))
  if (!target) throw new Error('no merge target')
  return target
}

export const mergeQ = (wrapper: VueWrapper, test: string) => wrapper.find(`[data-test="${test}"]`)
export const mergeWindowScreen = (wrapper: VueWrapper): string | undefined => wrapper.find('[data-test="merge-window"]').attributes('data-screen')

/** Wait until the window drew a screen (or says the read failed). */
export async function mergeLoaded(wrapper: VueWrapper): Promise<void> {
  await waitUntil(() => mergeWindowScreen(wrapper) !== 'loading' || mergeQ(wrapper, 'merge-read-failed').exists())
  await settle()
}

export interface MergeMountOptions {
  locale?: 'ko' | 'en' | 'ja'
}

/** Mount the merge window on a card and wait for its first read. The server of the card must be registered before. */
export async function mountMergeWindow(card: MergeCard, run: Partial<FlowGraphNodeRun> | null = MERGE_CONFLICT_RUN, options: MergeMountOptions = {}): Promise<VueWrapper> {
  installInspectorFeatureMessages()
  const { wrapper } = await mountApp(MergeWindow, { props: { target: mergeTarget(card, run) }, stubs: { ModelessShell: mergeShellStub }, locale: options.locale })
  await mergeLoaded(wrapper)
  return wrapper
}

/** Close every merge window a spec opened; the list of windows lives as long as the module. */
export function closeMergeWindowsAfterTest(): void {
  onTestFinished(() => { for (const window of [...mergeWindows]) closeMergeWindow(window.key) })
}

// --- The Inspector frame with the merge row ---------------------------------------------------------------------

const documentsStub = defineComponent({ props: { target: { type: Object, default: null } }, setup: () => () => h('p', { 'data-test': 'documents-stub' }, 'docs') })
const slotRows: Component = defineComponent({
  setup: () => () => h('div', { style: 'display:flex;flex-direction:column;gap:8px' },
    ['지시서', '레포트'].map((name) => h(InspectorSlotRow, { name, state: { label: '승인됨', tone: 'success' } }))),
})

/** The documents tab with two slot lines, the AI tab, and the real merge registration. */
export const mergeFrameRegistry = () => fixtureRegistry([
  registration({ key: 'taskCard', order: 403, requiresDocument: false, tab: { key: 'documents', component: slotRows } }),
  registration({ key: 'ai', order: 800, requiresDocument: false, tab: { key: 'ai', component: documentsStub } }),
  registration({ key: 'documents', order: 100, requiresDocument: false, tab: { key: 'documents', component: documentsStub } }),
  mergeRegistration,
])

/** Mount the Inspector frame on the card with the given node run. */
export async function mountMergeFrame(card: MergeCard, run: Partial<FlowGraphNodeRun> | null, extra: Record<string, unknown> = {}): Promise<VueWrapper> {
  installInspectorFeatureMessages()
  const wrapper = await mountOnRegistry({ selection: mergeSelection(card, run), ...extra }, mergeFrameRegistry())
  await settle(2)
  return wrapper
}

/** Mount the host that draws every open merge window with the real shell (the windows are in the page body). */
export async function mountMergeHost(): Promise<VueWrapper> {
  installInspectorFeatureMessages()
  closeMergeWindowsAfterTest()
  const { wrapper } = await mountApp(MergeWindows)
  return wrapper
}

/** The "open this card's merge window" requests the window sends out, in order (a click on a waiting card). */
export function mergeOpenRequests(): { flowId: string; nodeKey: string }[] {
  const heard: { flowId: string; nodeKey: string }[] = []
  const listener = (event: Event) => { heard.push((event as CustomEvent).detail) }
  window.addEventListener(OPEN_CARD_MERGE_EVENT, listener)
  onTestFinished(() => window.removeEventListener(OPEN_CARD_MERGE_EVENT, listener))
  return heard
}

/** The confirming button of the confirmation dialog that is open (the dialog is drawn in the page body). */
export const mergeConfirmButton = (): HTMLButtonElement => [...document.body.querySelectorAll<HTMLButtonElement>('.ui-confirm-actions button')].at(-1)!
