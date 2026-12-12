// Graphs, sessions and screen readers shared by the canvas selection specs.
import { serveIdleCanvasCompanions } from '@testkit/seed/features/designer/center/canvasCompanionReads'
import { vi } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { useVueFlow, type GraphEdge } from '@vue-flow/core'
import DesignerCenter from '@/features/designer/center/DesignerCenter.vue'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { LAYOUT_SAVE_DELAY_MS } from '@/features/designer/center/layoutSaveQueue'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { mountApp } from '@testkit/mount/mountApp'
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

type SessionOptions = NonNullable<Parameters<typeof createDesignerCenterSession>[0]>

/** a, b: movable; c: not movable (stays where it is even when selected). */
export function selectionGraph(): FlowGraph {
  return {
    flowId: 'f1',
    ownership: 'graph',
    viewport: { x: 0, y: 0, zoom: 1 },
    nodes: [
      { id: 'a', kind: 'requirement', title: 'A', state: 'done', x: 0, y: 0, positionSource: 'auto', movable: true },
      { id: 'b', kind: 'design', title: 'B', state: 'draft', x: 260, y: 0, positionSource: 'auto', movable: true },
      { id: 'c', kind: 'task', title: 'C', state: null, x: 100, y: 200, positionSource: 'auto', movable: false },
    ],
    edges: [{ id: 'seq:a>b', source: 'a', target: 'b', edgeClass: 'execution' }],
  }
}

const definition = (docType: string, label: string) => ({ nodeType: 'document', docType, paletteItemId: null, label, assignee: null })

const draftNode = (id: string, x: number) => ({
  id, kind: 'design', docType: 'L', title: id, state: 'draft', x, y: 320, movable: true, structureEditable: true, definition: definition('L', id),
})

/** An editable draft: gn_a → gn_b by the removable draft edge ge_ab. */
export function draftSelectionGraph(): FlowGraph {
  return {
    flowId: 'f1',
    ownership: 'unassigned',
    viewport: { x: 0, y: 0, zoom: 1 },
    nodes: [draftNode('gn_a', 0), draftNode('gn_b', 260)],
    edges: [{ id: 'ge_ab', source: 'gn_a', target: 'gn_b', edgeClass: 'execution', editable: true }],
    draft: { version: 2, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
    viewMode: 'draft',
  } as unknown as FlowGraph
}

/** The same draft with gn_a alone. */
export function singleDraftGraph(): FlowGraph {
  return { ...draftSelectionGraph(), nodes: [draftNode('gn_a', 0)], edges: [] } as unknown as FlowGraph
}

/** A Center session reading its Graph through `loadGraph`; every layout save goes into `saves`. */
export function selectionSession(
  loadGraph: () => FlowGraph,
  saves: FlowLayoutChange[],
  options: Partial<SessionOptions> = {},
): DesignerCenterSession {
  return createDesignerCenterSession({
    layoutSaveDelayMs: LAYOUT_SAVE_DELAY_MS,
    ...options,
    source: {
      isSample: false,
      loadGraph: async () => loadGraph(),
      saveLayout: async (_p, _f, change) => {
        saves.push(change)
        return { ignoredNodeIds: [] }
      },
    },
  })
}

/** A Center session over an editable draft: draft saves go into `drafts`, and every new card is answered with a key. */
export function draftSelectionSession(
  loadGraph: () => FlowGraph,
  drafts: FlowDraftContent[],
  saves: FlowLayoutChange[],
  draftSaveDelayMs: number,
): DesignerCenterSession {
  return createDesignerCenterSession({
    layoutSaveDelayMs: LAYOUT_SAVE_DELAY_MS,
    draftSaveDelayMs,
    readDrop: () => ({ nodeType: 'document', docType: 'T', paletteItemId: 'task', label: '구현', kind: 'task' }),
    source: {
      isSample: false,
      loadGraph: async () => loadGraph(),
      saveLayout: async (_p, _f, change) => {
        saves.push(change)
        return { ignoredNodeIds: [] }
      },
      saveDraft: async (_p, _f, version, content) => {
        drafts.push(content)
        const keyMap: Record<string, string> = {}
        content.nodes.filter((n) => n.isNew).forEach((n, i) => (keyMap[n.key] = `gn_new${i}`))
        return { version: version + 1, keyMap }
      },
      validateDraft: async () => ({ confirmable: true, issues: [] }),
      confirmDraft: async () => 1,
    },
  })
}

/** Lets the saves that are due go out (they wait LAYOUT_SAVE_DELAY_MS) and the screen follow them. */
export async function runDueSaves(clock: FakeClock): Promise<void> {
  for (let turn = 0; turn < 4; turn += 1) {
    await clock.advance(LAYOUT_SAVE_DELAY_MS)
    await settle()
  }
}

/** Mounts the Designer Center on `center` and opens Flow f1, the way every canvas spec starts. */
export async function mountCanvasScreen(center: DesignerCenterSession): Promise<VueWrapper<any>> {
  serveIdleCanvasCompanions()
  resizeObserverFake()
  center.setProject('p')
  const { wrapper } = await mountApp(DesignerCenter, { props: { center } })
  center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
  await settle(4)
  // Vue Flow emits its initialized event from a 1 ms timer after viewport setup.
  if (vi.isFakeTimers()) { await vi.advanceTimersByTimeAsync(1); await settle(2) }
  return wrapper as VueWrapper<any>
}

export const flowOf = () => useVueFlow('designer-canvas:f1')

export const selectionIds = (center: DesignerCenterSession): string[] => [...(center.activeView.value?.selectedNodeIds ?? [])]

export const selectedCards = (w: VueWrapper<any>) =>
  w.findAll('.vue-flow__node').filter((n) => n.find('.flow-node-card.is-selected').exists()).map((n) => n.attributes('data-id'))

export function shownNode(center: DesignerCenterSession, id: string) {
  const load = center.state.graphs.f1
  return load?.status === 'ready' ? load.graph.nodes.find((n) => n.id === id) : undefined
}

export function shownGraph(center: DesignerCenterSession): FlowGraph {
  const load = center.state.graphs.f1
  if (load?.status !== 'ready') throw new Error('not ready')
  return load.graph
}

export const shownIds = (center: DesignerCenterSession): string[] => shownGraph(center).nodes.map((n) => n.id)

export const canvasAttr = (w: VueWrapper<any>, name: string) => w.get('[data-test="designer-canvas"]').attributes(name)

export function pressKey(w: VueWrapper<any>, key: string): void {
  w.get('[data-test="designer-canvas"]').element.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
}

export function clickEdge(id: string): void {
  flowOf().emits.edgeClick({ event: new MouseEvent('click'), edge: flowOf().findEdge(id) as GraphEdge })
}

/** The Selection, its single Node, the Inspector's target and the cards drawn selected. */
export function selectedState(center: DesignerCenterSession, w: VueWrapper<any>) {
  return {
    ids: selectionIds(center),
    single: center.activeView.value!.selectedNodeId,
    inspector: center.activeSelection.value?.node.id ?? null,
    cards: selectedCards(w),
  }
}
