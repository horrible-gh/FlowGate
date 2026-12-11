// A fixture Inspector registry with injected parts, the Graph Nodes it is shown for, and the tab readers of the Frame specs.
import type { VueWrapper } from '@vue/test-utils'
import { computed, defineComponent, h } from 'vue'
import type { FlowGraph, FlowGraphNode, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import type { InspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { fixtureRegistry, probePart, registration } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const documentOf = (docId: string, typeCode: string) => ({ docId, typeCode, seq: 1, title: null, docReviewStatus: null, status: 'open', supersedes: [] })

export const REQUIREMENT_NODE: FlowGraphNode = { id: 'f:n1', kind: 'requirement', title: '로그인 토큰 만료 개선', state: 'done', x: 0, y: 0, document: documentOf('f.0001-R', 'R') }
export const TASK_NODE: FlowGraphNode = { id: 'f:n2', kind: 'task', title: '토큰 갱신 로직 수정', state: 'in_progress', x: 260, y: 0, document: documentOf('f.0002-T', 'T') }
/** A Node of a kind and state the Inspector does not know, without a document. */
export const UNKNOWN_NODE: FlowGraphNode = { id: 'f:n3', kind: 'future-kind', title: '새 종류', state: 'future-state', x: 520, y: 0 }

export const FRAME_GRAPH: FlowGraph = { flowId: 'f', nodes: [REQUIREMENT_NODE, TASK_NODE, UNKNOWN_NODE], edges: [], ownership: 'v01' }

/** The selection of one Node of `FRAME_GRAPH`. */
export const selectionOfNode = (node: FlowGraphNode): FlowGraphSelection => ({ projectId: 'p', graph: FRAME_GRAPH, node })

// Each part shows the Node it was given.
const tabPart = (tab: string) =>
  defineComponent({
    props: { target: { type: Object, required: true } },
    setup: (props) => () => h('div', { 'data-test': `injected-${tab}` }, (props.target as { title: string }).title),
  })

/**
 * One Content part per tab; the settings tab only on task cards (a requirement card has none), a header meta part that shows
 * the node id, and a header action button.
 */
export const INJECTED_REGISTRY: InspectorRegistry = fixtureRegistry([
  registration({ key: 'documents', order: 500, tab: { key: 'documents', component: tabPart('documents') } }),
  registration({ key: 'qna', order: 700, tab: { key: 'qna', component: tabPart('qna') } }),
  registration({ key: 'settings', order: 900, cardKinds: ['task'], tab: { key: 'settings', component: tabPart('settings') } }),
  registration({
    key: 'meta',
    order: 100,
    headerMeta: defineComponent({
      props: { target: { type: Object, required: true } },
      setup: (props) => () => h('span', { 'data-test': 'injected-meta' }, (props.target as { nodeId: string }).nodeId),
    }),
  }),
  registration({ key: 'action', order: 600, headerAction: defineComponent({ setup: () => () => h('button', { 'data-test': 'injected-action' }, 'go') }) }),
])

/** Mount the Inspector Frame with the given props on a registry. */
export async function mountOnRegistry(props: Record<string, unknown>, registry: InspectorRegistry, locale?: 'ko' | 'en' | 'ja'): Promise<VueWrapper> {
  const { wrapper } = await mountApp(DesignerInspector, { props: { registry, ...props }, locale })
  return wrapper
}

export const byTest = (wrapper: VueWrapper, test: string) => wrapper.get(`[data-test="${test}"]`)
const tabButtons = (wrapper: VueWrapper) => wrapper.findAll('[data-test="designer-inspector-tabs"] [role="tab"]')
export const tabLabels = (wrapper: VueWrapper) => tabButtons(wrapper).map((tab) => tab.text())
export const activeTabLabel = (wrapper: VueWrapper) => wrapper.get('[data-test="designer-inspector-tabs"] [role="tab"][aria-selected="true"]').text()
/** The `data-key` of each Content section shown in the tab area. */
export const sectionKeys = (wrapper: VueWrapper) => wrapper.findAll('[data-test="designer-inspector-section"]').map((section) => section.attributes('data-key'))

/** A key press on the tab with the given label. */
export function pressOnTab(wrapper: VueWrapper, label: string, key: string) {
  const tab = tabButtons(wrapper).find((item) => item.text() === label)
  if (!tab) throw new Error(`tab not rendered: ${label}`)
  return tab.trigger('keydown', { key })
}

export async function clickTab(wrapper: VueWrapper, label: string): Promise<void> {
  const tab = tabButtons(wrapper).find((item) => item.text() === label)
  if (!tab) throw new Error(`tab not rendered: ${label}`)
  await tab.trigger('click')
}

/** The document ids the Q&A tab number supplier was given (null: no target), in order; the spec clears it before it reads it. */
export const COUNTED_TARGETS: (string | null)[] = []

/** A tab number supplier that answers 3 for a target and null for none, noting what it was given. */
export const qnaCount = (target: { value: InspectorTarget | null }) =>
  computed(() => {
    COUNTED_TARGETS.push(target.value?.docId ?? null)
    return target.value ? 3 : null
  })

/**
 * A registry of probe parts: a document tab, a work plan part on the same tab, a Q&A tab with a number, a settings tab for
 * sequence task cards, a header action and a header badge that needs no document.
 */
export const LAYOUT_REGISTRY: InspectorRegistry = fixtureRegistry([
  registration({ key: 'documents', order: 500, tab: { key: 'documents', component: probePart('documents') } }),
  registration({ key: 'workPlan', order: 410, cardKinds: ['plan'], tab: { key: 'documents', component: probePart('workPlan') } }),
  registration({ key: 'qna', order: 700, tab: { key: 'qna', component: probePart('qna'), count: qnaCount } }),
  registration({ key: 'settings', order: 900, ownerships: ['v01'], cardKinds: ['task', 'research', 'design', 'test'], tab: { key: 'settings', component: probePart('settings') } }),
  registration({ key: 'actions', order: 600, headerAction: probePart('actions') }),
  registration({ key: 'badge', order: 100, requiresDocument: false, headerMeta: probePart('badge') }),
])
