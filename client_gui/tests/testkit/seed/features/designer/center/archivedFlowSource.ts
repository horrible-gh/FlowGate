// A Flow graph source kept in memory for the Center session specs of an archived Flow: one editable draft Flow of two cards,
// and the Center session opened on it, every write the session sends to the source counted.
import { onTestFinished, vi } from 'vitest'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { settle } from '@testkit/time/settle'

/** The Flow of the source: an editable draft with the cards `a` and `b`. */
export const ARCHIVE_FLOW_ID = 'p.ui.0152'

/** The source of the Flow, and its writes as `vi.fn` so a spec can tell none was sent. */
export function archivedFlowSource() {
  const graph = {
    flowId: ARCHIVE_FLOW_ID,
    ownership: 'graph',
    viewMode: 'draft',
    latestRevisionNo: 1,
    draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: 1 },
    nodes: ['a', 'b'].map((id, index) => ({
      id,
      kind: 'task',
      title: id,
      x: index * 300,
      y: 0,
      movable: true,
      structureEditable: true,
      definition: { nodeType: 'document', docType: 'T', rootBound: false, assignee: null, paletteItemId: null },
    })),
    edges: [],
    run: { runId: 'r', status: 'idle', lastEventSeq: 1 },
  } as unknown as FlowGraph
  const run = { runId: 'r', status: 'idle', openNodeKeys: [], nodeRuns: [], viewerCanApprove: true }
  return {
    isSample: false,
    loadGraph: vi.fn(async () => graph),
    loadRun: vi.fn(async () => run),
    saveLayout: vi.fn(async () => ({ ignoredNodeIds: [] })),
    saveDraft: vi.fn(async (_project: string, _flow: string, version: number) => ({ version: version + 1, keyMap: {}, removedNodeIds: [], removedEdgeIds: [] })),
    validateDraft: vi.fn(async () => ({ confirmable: true, issues: [] })),
    confirmDraft: vi.fn(async () => 2),
    startRun: vi.fn(async () => run),
    stopRun: vi.fn(async () => run),
    pauseRun: vi.fn(async () => run),
    resumeRun: vi.fn(async () => run),
    writeCardHold: vi.fn(async () => true),
    timeMachine: vi.fn(),
    saveNodeTitle: vi.fn(),
  }
}

export type ArchivedFlowSource = ReturnType<typeof archivedFlowSource>

/**
 * A Center session of the project `p` with the Flow open in a tab, its archive state answered by `readArchive`, and the
 * layout and draft saves due after 10 ms. The session is disposed when the test ends.
 */
export async function openArchivedCenter(
  readArchive: () => Promise<{ archived: boolean }>,
  source: ArchivedFlowSource = archivedFlowSource(),
): Promise<{ center: DesignerCenterSession; source: ArchivedFlowSource }> {
  const center = createDesignerCenterSession({ source: source as never, readArchive, layoutSaveDelayMs: 10, draftSaveDelayMs: 10 })
  onTestFinished(() => { center.dispose() })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: ARCHIVE_FLOW_ID, flowName: 'Archived Flow' })
  await settle(6)
  return { center, source }
}
