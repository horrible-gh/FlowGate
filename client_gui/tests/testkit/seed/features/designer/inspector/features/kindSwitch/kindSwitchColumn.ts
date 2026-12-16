// The Designer's centre column on a server Graph source with the bottom Inspector (real registry): the kind switch seen through
// the Center session that reads the Canvas again after a switch.
import { onTestFinished } from 'vitest'
import { defineComponent, h } from 'vue'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { createServerFlowGraphSource } from '@/features/designer/center/graph/serverFlowGraphSource'
import DesignerCenterColumn from '@/features/designer/shell/DesignerCenterColumn.vue'
import { fetchFlowCanvas, saveFlowCanvasLayout } from '@/features/project/flowCanvasApi'
import { mountApp } from '@testkit/mount/mountApp'
import { OTHER } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchCanvasServer'
import { switchScreenOf, type SwitchScreen } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { FLOW } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

export interface KindSwitchColumn extends SwitchScreen {
  center: DesignerCenterSession
  /** Select a Node of a Flow (the active Flow by default) and wait for the Inspector. */
  select: (nodeId: string, flowId?: string) => Promise<void>
  /** Open the second Flow in a new tab (it becomes the active Flow). */
  openOther: () => Promise<void>
  activate: (flowId: string) => Promise<void>
  /** The Canvas of a Flow as the session shows it: the Nodes with their key, type and document. */
  canvasNodes: (flowId?: string) => { id: string; docType: string | null; docId: string | null }[]
  /** The Graph the session shows for a Flow (the same object until the Flow is read again). */
  graphOf: (flowId: string) => unknown
  /** Take the column down: it unmounts and the session is disposed (also done when the test ends). */
  close: () => void
}

const WorkspaceStub = defineComponent({ name: 'DesignerWorkspace', render: () => h('section') })

/** Open the first Flow in the column. A spec calls this again after `close()` to start from a fresh session. */
export async function openKindSwitchColumn(): Promise<KindSwitchColumn> {
  const frames = projectEventFrames()
  const center = createDesignerCenterSession({
    source: createServerFlowGraphSource({ loadFlowCanvas: fetchFlowCanvas, saveFlowCanvasLayout }),
  })
  center.setProject('flowgate')
  const { wrapper } = await mountApp(DesignerCenterColumn, {
    props: { center, bottomHeight: 300 },
    stubs: { DesignerWorkspace: WorkspaceStub },
  })
  let closed = false
  const close = () => {
    if (closed) return
    closed = true
    wrapper.unmount()
    center.dispose()
  }
  onTestFinished(close)
  center.openFlow({ projectId: 'flowgate', flowId: FLOW, flowName: '0050' })
  await settle(4)

  const screen = switchScreenOf(wrapper, frames, [])
  const graphOf = (flowId: string) => {
    const load = center.state.graphs[flowId]
    if (load?.status !== 'ready') throw new Error(`Flow not ready: ${load?.status}`)
    return load.graph
  }
  return {
    ...screen,
    // The switch runs, the Center reads the Canvas again and the Inspector follows: that takes several turns.
    pickOther: async () => {
      await screen.pickOther()
      await settle(6)
    },
    switchKind: async () => {
      await screen.switchKind()
      await settle(6)
    },
    center,
    select: async (nodeId, flowId = FLOW) => {
      center.selectNode(flowId, nodeId)
      await settle(4)
    },
    openOther: async () => {
      center.openFlow({ projectId: 'flowgate', flowId: OTHER, flowName: '0051' })
      await settle(4)
    },
    activate: async (flowId) => {
      center.activateFlow(flowId)
      await settle(4)
    },
    canvasNodes: (flowId = FLOW) =>
      graphOf(flowId).nodes.map((node) => ({ id: node.id, docType: node.docType ?? null, docId: node.document?.docId ?? null })),
    graphOf,
    close,
  }
}
