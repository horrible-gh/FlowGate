import { defineComponent, inject } from 'vue'
import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { graphReadFake } from '@testkit/seed/features/designer/center/graphReadFake'
import { settle } from '@testkit/time/settle'
import { createDesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import DesignerCenterColumn from '@/features/designer/shell/DesignerCenterColumn.vue'
import { useProjectStore } from '@/features/project'
import { shellProject } from '@testkit/seed/features/designer/shell/designerShellScreen'

const request = (detail: Record<string, unknown>) => window.dispatchEvent(new CustomEvent('fg:open_flow', { detail }))

interface FlowNames { flowNames: (projectId: string, flowId: string) => unknown }

async function mountColumn(projectId: string | null) {
  const { source } = graphReadFake()
  const center = createDesignerCenterSession({ source })
  if (projectId) center.setProject(projectId)
  const given: { dock: FlowNames | null } = { dock: null }
  const Dock = defineComponent({
    setup() {
      given.dock = inject<FlowNames | null>(Symbol.for('flowgate.designer.bottomDockInspector'), null)
      return () => null
    },
  })
  await mountApp(DesignerCenterColumn, {
    props: { center, bottomHeight: 200 },
    stubs: { DesignerWorkspace: true, DesignerResizeHandle: true, DesignerBottomDock: Dock },
  })
  return { center, given }
}

describe('the Center column opens the Flow another part asks for', () => {
  it.each([['another project is open', 'flowgate'], ['no project is open', null]])('opens a Flow of the project the request names while %s, once', async (_name, projectId) => {
    const { center } = await mountColumn(projectId)
    request({ projectId: 'other', flowId: 'f9', flowName: 'Nine' })
    request({ projectId: 'other', flowId: 'f9', flowName: 'Nine' })
    await settle()
    expect(center.state.tabs.map((tab) => [tab.projectId, tab.flowId, tab.name])).toEqual([['other', 'f9', 'Nine']])
    expect(center.state.activeFlowId).toBe('f9')
    expect(center.state.views.f9?.selectedNodeIds ?? []).toEqual([])
  })

  it('opens nothing without a project to open it in', async () => {
    const { center } = await mountColumn(null)
    request({ flowId: 'f9', flowName: 'Nine' })
    await settle()
    expect(center.state.tabs).toEqual([])
  })

  it('gives the Inspector the names of an open Flow and its project', async () => {
    const { given } = await mountColumn('flowgate')
    useProjectStore().setCurrentProject({ ...shellProject('flowgate', 'FileForge') })
    request({ flowId: 'f1', flowName: 'One' })
    await settle()
    expect(given.dock!.flowNames('flowgate', 'f1')).toEqual({ flowName: 'One', projectName: 'FileForge' })
    expect(given.dock!.flowNames('elsewhere', 'f2')).toEqual({ flowName: null, projectName: null })
  })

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
