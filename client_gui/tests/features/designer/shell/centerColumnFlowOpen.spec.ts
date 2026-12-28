import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { graphReadFake } from '@testkit/seed/features/designer/center/graphReadFake'
import { settle } from '@testkit/time/settle'
import { createDesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import DesignerCenterColumn from '@/features/designer/shell/DesignerCenterColumn.vue'

const request = (detail: Record<string, unknown>) => window.dispatchEvent(new CustomEvent('fg:open_flow', { detail }))

describe('the Center column opens the Flow another part asks for', () => {
  it('opens a Flow once, comes back to an open one and selects no card', async () => {
    const { source } = graphReadFake()
    const center = createDesignerCenterSession({ source })
    center.setProject('flowgate')
    await mountApp(DesignerCenterColumn, {
      props: { center, bottomHeight: 200 },
      stubs: { DesignerWorkspace: true, DesignerResizeHandle: true, DesignerBottomDock: true },
    })
    request({ flowId: 'f1', flowName: 'One' })
    request({ flowId: 'f2', flowName: 'Two' })
    request({ flowId: 'f1', flowName: 'One' })
    request({})
    await settle()
    expect(center.state.tabs.map((tab) => tab.name)).toEqual(['One', 'Two'])
    expect(center.state.activeFlowId).toBe('f1')
    expect(center.state.views.f1?.selectedNodeIds ?? []).toEqual([])
    // A request that names its project opens the Flow there.
    request({ flowId: 'f3', flowName: 'Three', projectId: 'other' })
    await settle()
    expect(center.state.tabs.map((tab) => [tab.flowId, tab.projectId])).toEqual([['f1', 'flowgate'], ['f2', 'flowgate'], ['f3', 'other']])
  })
})
