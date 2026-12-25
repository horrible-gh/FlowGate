import { beforeEach, describe, expect, it } from 'vitest'
import { createDesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { mergeWindows } from '@/features/designer/inspector/features/merge/mergeWindows'
import DesignerCenterColumn from '@/features/designer/shell/DesignerCenterColumn.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { SUBFLOW_KEY, innerGraph, mainGraph } from '@testkit/seed/features/designer/center/subflowFlow'
import { mergeReply } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { settle } from '@testkit/time/settle'

const send = (name: string, detail: Record<string, unknown>) => window.dispatchEvent(new CustomEvent(name, { detail }))

async function mountColumn() {
  const center = createDesignerCenterSession({
    source: {
      isSample: false,
      loadGraph: async (_p, _f, _view, subflow) => (subflow ? innerGraph() : mainGraph()),
      findCard: async (_p, _f, nodeKey) => (nodeKey === 'gn_b' ? { subflowKey: SUBFLOW_KEY } : null),
    },
  })
  center.setProject('p')
  apiFake.on('GET /api/v1/flows/f1/nodes/gn_b/merge', mergeReply())
  await mountApp(DesignerCenterColumn, {
    props: { center, bottomHeight: 200 },
    stubs: { DesignerWorkspace: true, DesignerResizeHandle: true, DesignerBottomDock: true },
  })
  return center
}

describe('a link to a card inside a subflow', () => {
  beforeEach(() => {
    mergeWindows.splice(0)
  })

  it('the open card event (a search result, a notification) opens the Flow, that subflow and selects the card', async () => {
    const center = await mountColumn()
    send('fg:open_card', { projectId: 'p', flowId: 'f1', nodeKey: 'gn_b', flowName: 'F1' })
    await settle(8)
    expect(center.activeSubflow.value?.key).toBe(SUBFLOW_KEY)
    expect(center.activeSelectedNode.value?.id).toBe('gn_b')
  })

  it('the open merge event opens the subflow and then the card merge window', async () => {
    const center = await mountColumn()
    send('fg:open_card_merge', { flowId: 'f1', nodeKey: 'gn_b', flowName: 'F1' })
    await settle(8)
    expect(center.activeSubflow.value?.key).toBe(SUBFLOW_KEY)
    expect(mergeWindows).toHaveLength(1)
    expect(mergeWindows[0].target()).toMatchObject({ flowId: 'f1', nodeId: 'gn_b' })
  })
})
