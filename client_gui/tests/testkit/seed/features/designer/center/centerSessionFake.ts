// Recorded fake Flow source, Graph fixtures and palette drag data for the Center draft specs.
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource, FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'
import { DEFAULT_PALETTE_ITEMS, paletteItemDefinition, paletteNodeSpec, readPaletteDragData, writePaletteDragData } from '@/features/palette/paletteCatalog'
import { recordCalls, type RecordedSource } from '@testkit/seed/features/git/gitSourceFake'

export type FlowCalls = RecordedSource<FlowGraphSource>['calls']

export const unassigned = (version = 0, extra: Partial<FlowGraph> = {}): FlowGraph => ({
  flowId: 'f1',
  ownership: 'unassigned',
  nodes: [{ id: 'doc:r', kind: 'requirement', title: 'R', x: 0, y: 0, movable: true }],
  edges: [],
  draft: { version, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  viewMode: version > 0 ? 'draft' : null,
  ...extra,
})

export const graphNode = {
  id: 'gn_r', kind: 'requirement', title: 'R', state: 'done', x: 0, y: 0, movable: true, structureEditable: false,
  definition: { nodeType: 'document', docType: 'R', paletteItemId: null, label: 'R', assignee: null },
}

/** A Graph Flow showing its latest revision (2), with the run state on its card. */
export const runView = (extra: Partial<FlowGraph> = {}): FlowGraph => ({
  flowId: 'f1', ownership: 'graph', nodes: [graphNode], edges: [], draft: null, viewMode: 'revision',
  latestRevisionNo: 2, viewRevisionNo: 2, ...extra,
} as FlowGraph)

/** A memory DataTransfer carrying the Palette item `itemId`, the way a drag from the Palette fills it. */
export function dataTransfer(itemId: string) {
  const store = new Map<string, string>()
  const transfer = { setData: (k: string, v: string) => store.set(k, v), getData: (k: string) => store.get(k) ?? '', effectAllowed: 'none' }
  const item = DEFAULT_PALETTE_ITEMS.find((i) => i.id === itemId)!
  writePaletteDragData(transfer as unknown as DataTransfer, paletteItemDefinition(item, item.id === 'task' ? '구현' : item.id))
  return transfer
}

export const shown = (center: DesignerCenterSession): FlowGraph => {
  const load = center.state.graphs.f1
  if (load?.status !== 'ready') throw new Error('not ready')
  return load.graph as FlowGraph
}

/** The arguments of every call of one source method, in call order. */
export const argsOf = (calls: FlowCalls, method: string): unknown[][] =>
  calls.filter((c) => c.method === method).map((c) => c.args)

/** The `view` argument of every Graph read, in call order (no view = the server default). */
export const loadViews = (calls: FlowCalls) =>
  calls.filter((c) => c.method === 'loadGraph').map((c) => ({ view: c.args[2] as string | undefined }))

/**
 * A Center session on Flow f1 of project p over a recorded fake source. The first read answers
 * `graphs[0]`; further reads take the next graph, the last one repeats.
 */
export function draftSetup(graphs: FlowGraph[]) {
  const drafts: Array<{ version: number; content: FlowDraftContent }> = []
  const layouts: FlowLayoutChange[] = []
  const reads = [...graphs]
  const recorded = recordCalls<FlowGraphSource>({
    isSample: false,
    loadGraph: async () => (reads.length > 1 ? reads.shift()! : reads[0]),
    loadRevision: async () => null,
    saveLayout: async (_p: string, _f: string, change: FlowLayoutChange) => {
      layouts.push(change)
      return { ignoredNodeIds: [] }
    },
    saveDraft: async (_p: string, _f: string, version: number, content: FlowDraftContent) => {
      drafts.push({ version, content })
      const keyMap: Record<string, string> = {}
      content.nodes.filter((n) => n.isNew).forEach((n, i) => (keyMap[n.key] = `gn_new${drafts.length}${i}`))
      content.edges.filter((e) => e.isNew).forEach((e, i) => (keyMap[e.key] = `ge_new${drafts.length}${i}`))
      return { version: version + 1, keyMap }
    },
    validateDraft: async () => ({ confirmable: true, issues: [] }),
    confirmDraft: async () => 1,
  })
  const center = createDesignerCenterSession({
    source: recorded.source,
    layoutSaveDelayMs: 50,
    draftSaveDelayMs: 50,
    readDrop: (transfer) => {
      const definition = readPaletteDragData(transfer)
      return definition ? paletteNodeSpec(definition) : null
    },
  })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
  return { center, ...recorded, drafts, layouts }
}

/** Holds each draft save until the test releases it (the save runs on release). */
export function holdDraftSaves(source: FlowGraphSource): Array<() => void> {
  const held: Array<() => void> = []
  const save = source.saveDraft!
  source.saveDraft = (p: string, f: string, v: number, c: FlowDraftContent) =>
    new Promise<Awaited<ReturnType<typeof save>>>((resolve, reject) => held.push(() => void save(p, f, v, c).then(resolve, reject)))
  return held
}
