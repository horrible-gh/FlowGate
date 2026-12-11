import { describe, expect, it } from 'vitest'
import { defineComponent, h, inject } from 'vue'
import { mountApp } from '@testkit/mount/mountApp'
import { argsOf } from '@testkit/seed/features/designer/center/centerSessionFake'
import { card, graphOf, ts } from '@testkit/seed/features/designer/center/graph/nodeTitleGraphs'
import { recordCalls } from '@testkit/seed/features/git/gitSourceFake'
import { settle } from '@testkit/time/settle'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph, FlowGraphTitleState } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import type { NodeTitleSaveOutcome } from '@/features/designer/center/graph/nodeTitle'
import DesignerCenterColumn from '@/features/designer/shell/DesignerCenterColumn.vue'

type TitleSaver = ((flowId: string, nodeId: string, title: string) => Promise<NodeTitleSaveOutcome>) | null

/** What the column hands the Bottom Dock for the Inspector: the title saver is the part under test. */
async function mountColumn(center: DesignerCenterSession) {
  let provided: { saveTitle: TitleSaver } | null = null
  const DockStub = defineComponent({
    setup() {
      provided = inject(Symbol.for('flowgate.designer.bottomDockInspector'), null)
      return () => h('div')
    },
  })
  await mountApp(DesignerCenterColumn, {
    props: { center, bottomHeight: 300 },
    stubs: { DesignerWorkspace: true, DesignerResizeHandle: true, DesignerBottomDock: DockStub },
  })
  await settle()
  return () => provided!.saveTitle
}

describe('the Center column carries the title save of the Inspector header to the session', () => {
  it('saves for the Flow and card it is given, not the active Flow', async () => {
    const answer: FlowGraphTitleState = ts('X', 1)
    const graph: FlowGraph = graphOf([card('n_a')])
    const recorded = recordCalls<FlowGraphSource>({
      isSample: false,
      loadGraph: async () => graph,
      saveNodeTitle: async () => answer,
    })
    const center = createDesignerCenterSession({ source: recorded.source })
    center.setProject('p')
    center.openFlow({ projectId: 'p', flowId: 'p.ui.other', flowName: 'Other' })
    center.openFlow({ projectId: 'p', flowId: 'p.ui.shown', flowName: 'Shown' })
    await settle(4)
    expect(center.state.activeFlowId).toBe('p.ui.shown')
    const saveTitle = await mountColumn(center)
    expect(typeof saveTitle()).toBe('function')
    expect(await saveTitle()!('p.ui.other', 'n_a', ' 새 제목 ')).toEqual({ ok: true, titleState: answer })
    expect(argsOf(recorded.calls, 'saveNodeTitle')).toEqual([['p', 'p.ui.other', 'n_a', ' 새 제목 ']])
  })

  it('carries no title saver when the session saves no titles', async () => {
    const center = createDesignerCenterSession({ source: { isSample: false, loadGraph: async () => graphOf([card('n_a')]) } })
    center.setProject('p')
    const saveTitle = await mountColumn(center)
    expect(saveTitle()).toBeNull()
  })
})
