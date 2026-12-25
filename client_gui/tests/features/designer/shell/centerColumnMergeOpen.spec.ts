import { beforeEach, describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { mergeReply } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { graphReadFake } from '@testkit/seed/features/designer/center/graphReadFake'
import { settle } from '@testkit/time/settle'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { mergeWindows } from '@/features/designer/inspector/features/merge/mergeWindows'
import DesignerCenterColumn from '@/features/designer/shell/DesignerCenterColumn.vue'

const GRAPH = {
  flowId: 'f1', edges: [],
  nodes: [
    { id: 'gn_4', kind: 'task', title: 'Four', x: 0, y: 0, nodeRun: { status: 'review', openedAt: null, finishedAt: null, resultDocId: null, integrationStatus: 'conflict', integrationReason: 'merge_session:31' } },
  ],
} as unknown as FlowGraph

/** A Center session of project `flowgate` with Flow f1 open and read; the reads of every other Flow wait. */
async function openedCenter() {
  const { source, reads } = graphReadFake()
  const center = createDesignerCenterSession({ source })
  center.setProject('flowgate')
  center.openFlow({ projectId: 'flowgate', flowId: 'f1', flowName: 'F1' })
  await settle()
  reads[0].resolve(GRAPH)
  await settle()
  return { center, reads, tabs: () => center.state.tabs.map((tab) => ({ flowId: tab.flowId, name: tab.name })) }
}

async function mountColumn(center: DesignerCenterSession) {
  apiFake.on('GET /api/v1/flows/f1/nodes/gn_4/merge', mergeReply())
  const { wrapper } = await mountApp(DesignerCenterColumn, {
    props: { center, bottomHeight: 200 },
    stubs: { DesignerWorkspace: true, DesignerResizeHandle: true, DesignerBottomDock: true },
  })
  await settle()
  return wrapper
}

const requestMerge = (detail: Record<string, unknown>) => window.dispatchEvent(new CustomEvent('fg:open_card_merge', { detail }))
const selectedOf = (center: DesignerCenterSession, flowId: string) => center.state.views[flowId]?.selectedNodeIds ?? []

describe('the Center column turns "open this card merge" into one selection and one tab request', () => {
  beforeEach(() => {
    mergeWindows.splice(0)
  })

  it('selects the card of a node key and asks the Inspector for its merge tab', async () => {
    const { center } = await openedCenter()
    await mountColumn(center)
    requestMerge({ flowId: 'f1', nodeKey: 'gn_4' })
    await settle(4)
    expect(center.state.activeFlowId).toBe('f1')
    expect(selectedOf(center, 'f1')).toEqual(['gn_4'])
    expect(mergeWindows[0].target()).toMatchObject({ flowId: 'f1', nodeId: 'gn_4' })
    const first = mergeWindows[0].raise
    requestMerge({ flowId: 'f1', nodeKey: 'gn_4' })
    await settle(4)
    expect(mergeWindows).toHaveLength(1)
    expect(mergeWindows[0].raise).toBe(first + 1)
    // The merge id of Git and the row or window event resolve to the same already open card.
    requestMerge({ flowId: 'f1', mergeId: 31 })
    await settle(4)
    requestMerge({ flowId: 'f1', nodeKey: 'gn_4' })
    await settle(4)
    expect(mergeWindows).toHaveLength(1)
    expect(mergeWindows[0].raise).toBe(first + 3)
  })

  it('finds the card whose integration is the Git merge session and opens another Flow first', async () => {
    const { center, tabs } = await openedCenter()
    await mountColumn(center)
    requestMerge({ flowId: 'f1', mergeId: 31 })
    await settle(4)
    expect(selectedOf(center, 'f1')).toEqual(['gn_4'])
    requestMerge({ flowId: 'f9', nodeKey: 'gn_1', flowName: 'Nine' })
    await settle(4)
    expect(tabs()).toEqual([{ flowId: 'f1', name: 'F1' }, { flowId: 'f9', name: 'Nine' }])
    // The card is selected only after the Flow has been read.
    expect(selectedOf(center, 'f9')).toEqual([])
  })

  it('opens the Flow in the project the request names and shows the merge there', async () => {
    const { center, reads } = await openedCenter()
    await mountColumn(center)
    apiFake.on('GET /api/v1/flows/f9/nodes/gn_4/merge', mergeReply())
    requestMerge({ projectId: 'other', flowId: 'f9', nodeKey: 'gn_4', flowName: 'Nine' })
    await settle(4)
    expect(center.state.tabs.map((tab) => [tab.flowId, tab.projectId])).toEqual([['f1', 'flowgate'], ['f9', 'other']])
    // Another tab chosen before the Flow is read does not change the project of the waiting request.
    center.activateFlow('f1')
    reads.find((read) => read.flowId === 'f9')!.resolve({ ...GRAPH, flowId: 'f9' })
    await settle(4)
    expect(mergeWindows).toHaveLength(1)
    expect(mergeWindows[0].target()).toMatchObject({ projectId: 'other', flowId: 'f9', nodeId: 'gn_4' })
  })
})
