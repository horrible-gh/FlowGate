// A Center session on one editable draft Flow with an in-memory Graph source; the saves it sends are counted and the layouts kept.
import { vi } from 'vitest'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource, FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

/** The save delay the Center session specs give the layout and draft saves. */
export const SAVE_DELAY_MS = 50

export interface CenterFake {
  center: DesignerCenterSession
  source: FlowGraphSource
  layouts: FlowLayoutChange[]
  shown(): FlowGraph
  at(nodeId: string): [number, number] | null
  drop(x: number, y: number): boolean
}

/**
 * The Center session of project `p` with Flow `f1` open on the Graph `graph()`. `issueKeys` makes a draft save
 * rename every new node and edge to a stored key (`gn_new0`, ...); without it the keys stay as they are.
 */
export function openCenter(graph: () => FlowGraph, issueKeys = true): CenterFake {
  const layouts: FlowLayoutChange[] = []
  let keySeq = 0
  const source: FlowGraphSource = {
    isSample: false,
    loadGraph: vi.fn(async () => graph()),
    saveLayout: vi.fn(async (_p, _f, change: FlowLayoutChange) => {
      layouts.push(change)
      return { ignoredNodeIds: [] }
    }),
    saveDraft: vi.fn(async (_p, _f, version, content: FlowDraftContent) => ({
      version: version + 1,
      keyMap: issueKeys
        ? Object.fromEntries([...content.nodes, ...content.edges].filter((x) => x.isNew).map((x) => [x.key, `gn_new${keySeq++}`]))
        : {},
    })),
    validateDraft: vi.fn(async () => ({ confirmable: true, issues: [] })),
    confirmDraft: vi.fn(async () => 1),
  }
  const spec = { nodeType: 'document', docType: 'T', paletteItemId: null, label: 'T', kind: 'task' }
  const center = createDesignerCenterSession({ source, layoutSaveDelayMs: SAVE_DELAY_MS, draftSaveDelayMs: SAVE_DELAY_MS, readDrop: () => spec })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
  const shown = () => {
    const load = center.state.graphs.f1
    if (load?.status !== 'ready') throw new Error('not ready')
    return load.graph as FlowGraph
  }
  const at = (nodeId: string) => {
    const found = shown().nodes.find((node) => node.id === nodeId)
    return found ? [found.x, found.y] as [number, number] : null
  }
  const drop = (x: number, y: number) => center.dropOnCanvas('f1', { getData: () => 'x' }, x, y)
  return { center, source, layouts, shown, at, drop }
}

/** Every position the layout saves stored, last one per node. */
export const storedPositions = (layouts: FlowLayoutChange[]) =>
  Object.fromEntries(layouts.flatMap((change) => change.positions).map((p) => [p.nodeId, [p.x, p.y]]))

/** Runs the Center's save delays on the fake clock, a few rounds, and lets the answers settle. */
export async function flushSaves(clock: FakeClock): Promise<void> {
  for (let round = 0; round < 3; round += 1) {
    await clock.advance(SAVE_DELAY_MS)
    await settle(6)
  }
}
