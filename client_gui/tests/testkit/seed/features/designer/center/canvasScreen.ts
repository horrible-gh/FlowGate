// Mounts the designer center on a fake Graph source with Flow f1 open, plus the canvas size, key and edge helpers.
import { serveIdleCanvasCompanions } from '@testkit/seed/features/designer/center/canvasCompanionReads'
import { onTestFinished } from 'vitest'
import { useVueFlow, type GraphEdge } from '@vue-flow/core'
import type { VueWrapper } from '@vue/test-utils'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import DesignerCenter from '@/features/designer/center/DesignerCenter.vue'
import type { DesignerCenterSessionOptions } from '@/features/designer/center/centerSessionTypes'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'

export type GraphLoader = FlowGraph | ((view?: string) => FlowGraph)

export interface CanvasScreenOptions {
  graph: GraphLoader
  source?: Partial<FlowGraphSource>
  session?: Partial<DesignerCenterSessionOptions>
  locale?: 'ko' | 'en' | 'ja'
}

export interface CanvasScreen {
  wrapper: VueWrapper
  center: DesignerCenterSession
}

/** Fake the sizes jsdom cannot measure: the resize observer and the element size of every element. */
export function measuredCanvas(): void {
  resizeObserverFake()
  elementSize(HTMLElement.prototype, { width: 800, height: 600 })
}

/**
 * Mount DesignerCenter on a session whose Graph source is the given one, then open Flow f1 of project p.
 * Saves are not delayed unless `session` says so.
 */
export async function mountCanvasScreen(options: CanvasScreenOptions): Promise<CanvasScreen> {
  serveIdleCanvasCompanions()
  const { graph, source = {}, session = {}, locale } = options
  const center = createDesignerCenterSession({
    draftSaveDelayMs: 0,
    layoutSaveDelayMs: 0,
    ...session,
    source: {
      isSample: false,
      loadGraph: async (_p, _f, view?: string) => (typeof graph === 'function' ? graph(view) : graph),
      saveLayout: async () => ({ ignoredNodeIds: [] }),
      ...source,
    } as FlowGraphSource,
  })
  onTestFinished(() => center.dispose())
  center.setProject('p')
  const { wrapper } = await mountApp(DesignerCenter, { props: { center }, locale })
  center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
  await settle(4)
  return { wrapper, center }
}

/** A draft source that keeps every saved draft in `saved` and accepts every validation and confirmation. */
export function recordedDrafts(saved: FlowDraftContent[]): Partial<FlowGraphSource> {
  return {
    saveDraft: async (_p, _f, version, content) => {
      saved.push(content)
      return { version: version + 1, keyMap: {} }
    },
    validateDraft: async () => ({ confirmable: true, issues: [] }),
    confirmDraft: async () => 1,
  }
}

/** Click an Edge the way Vue Flow reports it: through its own edgeClick emit. */
export function clickEdge(id: string): void {
  const flow = useVueFlow('designer-canvas:f1')
  flow.emits.edgeClick({ event: new MouseEvent('click'), edge: flow.findEdge(id) as GraphEdge })
}

/** Press a key on the Canvas element. */
export function pressCanvasKey(wrapper: VueWrapper, key: string): void {
  wrapper.get('[data-test="designer-canvas"]').element.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
}
